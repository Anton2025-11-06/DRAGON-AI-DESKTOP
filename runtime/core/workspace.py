# -*- coding: utf-8 -*-
"""桌面端 LocalWorkspace：本机持久工作区 + Python/Node.js 运行环境。

与云端 OpenSandboxWorkspace 的接口语义对齐（workdir / get_backend /
list_skills / get_instructions），底层换成 agentscope LocalBackend，
工作目录落在 userData/workspace，跨会话保留，安装后自动引导生成
Python venv 与 Node.js 运行时（见 runtime/bootstrap.py）。
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from agentscope.skill import LocalSkillLoader
from agentscope.tool._builtin._backend import ExecResult, LocalBackend

from . import config


class WindowsSafeBackend(LocalBackend):
    """修复 agentscope Bash 在 Windows 上的引号破坏。

    上游 Bash 把整条命令作为单个 argv 元素交给 ["cmd","/c",raw]，
    asyncio 的 list2cmdline 会把 raw 里的双引号再转义成 \"，
    cmd 收到后把带引号的串当命令名/把 \" 透传给子进程——
    凡带引号的命令（python -c "..."、带空格路径）必坏。
    这里拦截 cmd 包装，改用 create_subprocess_shell 直传原始命令行
    （shell=True 不做 argv 转义），保留模型预期的 cmd 引号语义。
    """

    async def exec_shell(self, command, *, cwd=None, timeout=None) -> ExecResult:
        if (os.name == "nt" and len(command) == 3
                and command[0] == "cmd" and command[1] == "/c"):
            raw = command[2]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                proc = await asyncio.create_subprocess_shell(
                    raw, cwd=cwd, stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    creationflags=flags)
            except (FileNotFoundError, NotADirectoryError, OSError) as exc:
                return ExecResult(exit_code=127, stdout=b"",
                                  stderr=str(exc).encode("utf-8"))
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                return ExecResult(exit_code=-1, stdout=b"", stderr=b"timed out")
            return ExecResult(exit_code=proc.returncode or 0,
                              stdout=stdout, stderr=stderr)
        return await super().exec_shell(command, cwd=cwd, timeout=timeout)


class LocalWorkspace:
    workdir: str
    workspace_id: str = "local-workspace"

    def __init__(self, workdir: Optional[str] = None):
        config.ensure_dirs()
        self.workdir = str(Path(workdir or config.WORKSPACE).resolve())
        Path(self.workdir).mkdir(parents=True, exist_ok=True)
        for sub in ("skills", "Memory", "output", "tmp"):
            (Path(self.workdir) / sub).mkdir(exist_ok=True)
        self._backend = WindowsSafeBackend()

    def get_backend(self) -> LocalBackend:
        return self._backend

    async def list_skills(self, agent_id: str = "harness_agent") -> list[Any]:
        """把本地技能仓库直接交给 agentscope LocalSkillLoader（scan_subdir=True）。"""
        skills_dir = Path(self.workdir) / "skills"
        if not skills_dir.exists():
            return []
        return [LocalSkillLoader(directory=str(skills_dir), scan_subdir=True)]

    async def get_instructions(self) -> str:
        py = config.python_executable()
        node = config.node_executable()
        pkgs = config.workspace_packages()
        pkg_text = "、".join(pkgs[:12]) + (f" 等 {len(pkgs)} 个" if len(pkgs) > 12 else "")
        os_line = (
            "- 操作系统：Windows。命令由 cmd.exe（`Bash` 工具）或原生 PowerShell（`PowerShell` 工具）执行；"
            "不要使用 Linux 命令 / bash 语法（ls、cat、rm、find、grep、sed、awk、python3、heredoc 等）。\n"
            if os.name == "nt" else ""
        )
        return (
            "\n\n【本地工作区环境】\n"
            f"- 工作目录：{self.workdir}\n"
            f"{os_line}"
            f"- Python：{py}\n"
            f"- Node.js：{node}\n"
            f"- npm / npx：{config.npm_executable()} / {config.npx_executable()}\n"
            f"- 已内置工作台常用 Python 包：{pkg_text}\n"
            "- 需要其它包时可直接 `pip install <包名>`（优先从随包离线 wheels 安装）或 `npm install`。\n"
            "- 这是用户本机工作区，可以直接读写本机文件；风险操作在「每次询问」模式下会请求用户确认。\n"
        )

    async def exec_code(self, language: str, code: str, timeout: float = 60.0) -> dict:
        """在工作区内执行一段 Python 或 Node.js 代码（供工作区页与工具调用）。"""
        lang = (language or "").lower()
        tmp = Path(self.workdir) / "tmp"
        tmp.mkdir(exist_ok=True)
        if lang == "python":
            script = tmp / "_desktop_run.py"
            cmd = [config.python_executable(), str(script)]
        elif lang == "node":
            script = tmp / "_desktop_run.mjs"
            cmd = [config.node_executable(), str(script)]
        else:
            return {"exitCode": 127, "stdout": "", "stderr": f"不支持的语言: {language}"}
        script.write_text(code, encoding="utf-8")
        res = await self._backend.exec_shell(cmd, cwd=self.workdir, timeout=timeout)
        return {"exitCode": res.exit_code, "stdout": res.stdout, "stderr": res.stderr}

    def runtime_info(self) -> dict:
        py = config.python_executable()
        node = config.node_executable()
        wheels = config.bundled_root() / "wheels"
        return {
            "workdir": self.workdir,
            # 设置页要展示链路信息，别名与端口/基址/数据目录一并给出
            "workspace": self.workdir,
            "userData": str(config.USER_DATA),
            "port": config.HARNESS_PORT,
            "baseUrl": f"http://127.0.0.1:{config.HARNESS_PORT}",
            "python": py,
            "node": node,
            "npm": config.npm_executable(),
            "npx": config.npx_executable(),
            "pythonBundled": str(config.PYTHON_VENV) in py or str(config.RUNTIME_DIR) in py,
            "nodeBundled": str(config.NODE_DIR) in node or str(config.RUNTIME_DIR) in node,
            "offlineWheels": str(wheels),
            "wheelCount": len(list(wheels.glob("*.whl"))) if wheels.is_dir() else 0,
            "workspacePackages": config.workspace_packages(),
            "processEnv": config.runtime_env().get("PATH", ""),
        }


def list_dir(path: str) -> dict:
    root = Path(config.WORKSPACE).resolve()
    cur = Path(path or root).resolve()
    try:
        cur.relative_to(root)
    except ValueError:
        cur = root
    items = []
    if cur.is_dir():
        for entry in sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            # node_modules/.venv 是运行时冗余；cloud-kb 是云端知识库预览缓存，不污染用户目录树
            if entry.name.startswith(".venv") or entry.name in ("node_modules", config.KB_CACHE_DIR.name):
                continue
            try:
                st = entry.stat()
                items.append({"name": entry.name,
                              "type": "dir" if entry.is_dir() else "file",
                              "size": 0 if entry.is_dir() else st.st_size,
                              "mtime": int(st.st_mtime)})
            except OSError:
                continue
    return {"workspace": str(root), "current_path": str(cur),
            "parent_path": str(cur.parent) if cur != root else "", "items": items}


def read_file(path: str, max_bytes: int = 200_000) -> dict:
    """读取工作区文本文件。

    只按需读前 max_bytes 字节（历史实现先 read_bytes 整文件再切片，几十 MB 的
    CSV/日志会把 sidecar 卡住），二进制检测也只看头部 4KB；同时带 mtime 供预览页
    判断内容版本，避免依赖单独 stat 接口。
    """
    root = Path(config.WORKSPACE).resolve()
    p = Path(path).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise ValueError("越出本地工作区边界")
    if not p.is_file():
        raise ValueError("文件不存在")
    max_bytes = max(1, min(int(max_bytes or 200_000), 32 * 1024 * 1024))
    try:
        st = p.stat()
    except OSError as e:
        raise ValueError(f"文件不可读: {e}")
    with p.open("rb") as fh:
        head = fh.read(min(max_bytes, 4096))
        if b"\x00" in head:
            return {"path": str(p), "name": p.name, "size": st.st_size,
                    "mtime": int(st.st_mtime), "mtimeMs": st.st_mtime_ns // 1_000_000,
                    "binary": True, "content": "（二进制文件）"}
        rest = fh.read(max(0, max_bytes - len(head))) if st.st_size > len(head) else b""
    data = head + rest
    text = data.decode("utf-8", errors="replace")
    return {"path": str(p), "name": p.name, "size": st.st_size,
            "mtime": int(st.st_mtime), "mtimeMs": st.st_mtime_ns // 1_000_000,
            "truncated": st.st_size > max_bytes, "binary": False, "content": text}


def write_file(path: str, content: str) -> dict:
    root = Path(config.WORKSPACE).resolve()
    p = Path(path).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise ValueError("越出本地工作区边界")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return {"path": str(p), "name": p.name, "size": p.stat().st_size}


def delete_entry(path: str) -> dict:
    root = Path(config.WORKSPACE).resolve()
    p = Path(path).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise ValueError("越出本地工作区边界")
    if p == root:
        raise ValueError("不允许删除工作区根目录")
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()
    return {"path": str(p), "deleted": True}
