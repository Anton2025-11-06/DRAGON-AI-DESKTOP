# -*- coding: utf-8 -*-
"""首次启动自动引导：生成 Python venv + Node.js(含 npm/npx) + 本地工作区。

Electron 主进程分两阶段调用 ``python runtime/bootstrap.py``（用环境变量
``DRAGON_BOOTSTRAP_STAGE`` 指定，默认 ``all``）：

- ``core``     工作区目录 + Python venv + sidecar 自身依赖 + Node 校验。
               这一步决定 harness 能不能起来，必须快。
- ``workspace`` 个人工作台常用包（numpy/pandas/matplotlib…）。体积大、
               装起来慢，放到界面已经能用之后在后台补，装齐前工作台功能降级。

随包资源布局（打包后位于 resources/bundled-runtime）：
  bundled-runtime/python/   # 便携 Python 3.13（python.exe + Lib + DLLs）
  bundled-runtime/node/     # node.exe + npm.cmd/npx.cmd + node_modules/npm
  bundled-runtime/wheels/   # 两组 requirements 的离线 wheels
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

RUNTIME_ROOT = Path(__file__).resolve().parent
APP_ROOT = RUNTIME_ROOT.parent
BUNDLED = (APP_ROOT / "bundled-runtime"
           if (APP_ROOT / "bundled-runtime").exists()
           else APP_ROOT / "resources" / "runtime")
WHEELS_DIR = BUNDLED / "wheels"
ASR_REQ = RUNTIME_ROOT / "asr-requirements.txt"
MARKER = "DRAGON_BOOTSTRAP"


def _run(cmd: list[str], *, timeout: int = 900, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", env=env)
        return p.returncode, (p.stdout + "\n" + p.stderr).strip()[-2000:]
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def _exe(name: str, rel: str) -> str:
    """按平台拼可执行文件相对路径（rel 为 python / node）。"""
    if os.name != "nt":
        return f"{rel}/bin/{name}"
    return f"{rel}/{name}.exe"


def runtime_providers(name: str, user_data: Path) -> list[Path]:
    """随包目录与已释放副本的候选位置（随包优先，不再整份拷进 userData）。

    把 300MB+ 的工具链 copytree 到用户目录是首次启动空等十几分钟的主因：venv
    只需要一个「能执行的解释器」，随包目录在安装目录里只读且长期存在，直接指
    过去就行。仅当随包缺失（开发态散装运行）才回落到 userData/runtime。
    """
    exe = _exe("python" if name == "python" else "node",
               "python" if name == "python" else "node")
    return [BUNDLED / exe, user_data / "runtime" / exe]


def bundled_executable(name: str, user_data: Path) -> Path | None:
    for c in runtime_providers(name, user_data):
        if c.exists():
            return c
    return None


def _copy_runtime_bundle(name: str, user_data: Path) -> dict:
    """就地使用随包 Python / Node（保留旧接口名，供 Electron 侧日志字段兼容）。"""
    exe = bundled_executable(name, user_data)
    if exe is None:
        return {"ok": False, "mode": "not-bundled"}
    mode = "bundled-in-place" if str(exe).startswith(str(BUNDLED)) else "unpacked-copy"
    return {"ok": True, "path": str(exe), "mode": mode}


def _pip_install(py: Path, req_files: list[Path], offline: bool,
                 index: str = "", timeout: int = 900) -> tuple[int, str]:
    cmd = [str(py), "-m", "pip", "install", "--disable-pip-version-check",
           "--no-warn-script-location"]
    if offline:
        cmd += ["--no-index", "--find-links", str(WHEELS_DIR)]
    elif index:
        # 不给 index 就沿用这台机器自己的 pip 配置：用户配了内网源时必须优先听他的
        cmd += ["--index-url", index]
    for req in req_files:
        cmd += ["-r", str(req)]
    return _run(cmd, timeout=timeout)


# 联网装包的候选源。为什么不是「联网回落一次」就收工：现场遇到过用户机器的 pip
# 全局配置指向清华源，而该源对 pip 的请求一律回 403（同一 URL 浏览器拿是 200），
# pip 报的是 "Could not find a version ... (from versions: none)" —— 看着像压根没有
# 这个包，实际是索引拒绝了这个客户端。只试一次会把人推向「你的环境有问题」，
# 换个源几秒就装上了；本地语音引擎那次就是在这里装不上的。
PIP_INDEXES = (
    "",                                              # 先按这台机器自己的配置
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://pypi.org/simple",
    "https://mirrors.cloud.tencent.com/pypi/simple",
)
# 判定「像索引问题」的输出形状。真依赖冲突故意不在里面：那种换源也不会好，
# 重试只会把一次注定失败的装机拖成四倍时长，还把真正那句冲突信息冲出视野。
_INDEX_HINTS = ("no matching distribution", "403", "404", "cannot connect",
                "connection aborted", "connection refused", "connectionerror",
                "timed out", "read timeout", "ssl:", "max retries exceeded",
                "no routes to host", "name resolution", "http error 5")


_FROM_VERSIONS = re.compile(r"from versions:\s*([^)]*)\)", re.I)


def _index_trouble(out: str) -> bool:
    """这句报错像「索引没答上话」吗？

    括号里那份候选名单就是分界线：``(from versions: none)`` 是一个候选都没拿到
    （被 403 拒了 / 连不通），换源有戏；``(from versions: 1.0.0, 1.1.1)`` 恰恰证明
    索引答得上来，只是没有要的那个版本，再换三把源也只是白等。
    """
    low = (out or "").lower()
    m = _FROM_VERSIONS.search(out or "")
    if m and m.group(1).strip() not in ("none", ""):
        return False
    return any(h in low for h in _INDEX_HINTS)


def _pip_install_any(py: Path, req_files: list[Path],
                     offline: bool) -> tuple[int, str, str]:
    """离线 wheels -> 本机默认源 -> 逐个公共镜像。返回 (退出码, 末次输出, 命中的源)。

    镜像那几轮每次只给 420s：四把源全试完也该远小于调用方给子进程的时限，
    别让一个死掉的镜像把整次引导吊住。
    """
    code, out = _pip_install(py, req_files, offline)
    if code == 0:
        return code, out, "wheels" if offline else "default"
    if offline:
        code, out = _pip_install(py, req_files, False)
        if code == 0:
            return code, out, "default"
    if not _index_trouble(out):
        return code, out, ""
    for idx in PIP_INDEXES[1:]:
        code, out = _pip_install(py, req_files, False, idx, timeout=420)
        if code == 0:
            return code, out, idx
    return code, out, ""


def _mark(path: Path, payload: dict) -> None:
    """落一个 JSON 标记，让 sidecar/界面知道工作台包到底装没装。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except OSError:
        pass


# sidecar 起身必须能 import 的核心依赖：python.exe 存在不代表 venv 可用。
# 后台 workspace 引导在建 venv 中途被强杀，会留下 pyvenv.cfg 没写完、
# site-packages 为空的半成品；下次启动若按 existing-venv 直接复用它起 sidecar，
# 就会 ModuleNotFoundError: No module named 'fastapi'。
# 末尾的 uvicorn.protocols.websockets.auto 是故意加的：装包中途被打断还会留下
# 缺 __init__.py 的残缺 websockets 目录（变成 namespace 包遮蔽系统里的真包），
# 只 import uvicorn 不触发它，要等 uvicorn.run() 加载协议时才炸
# ImportError: cannot import name '__version__' from 'websockets' (unknown location)。
_CORE_IMPORTS = "fastapi, agentscope, uvicorn, uvicorn.protocols.websockets.auto"


def _venv_healthy(py: Path) -> bool:
    """在候选解释器里实测 import 核心依赖，过了才允许拿去起 sidecar / 装包。"""
    if not py.exists():
        return False
    code, _out = _run([str(py), "-c", f"import {_CORE_IMPORTS}"], timeout=60)
    return code == 0


def _quarantine_venv(venv: Path) -> None:
    """把半成品 venv 挪出原位：留着会被下次启动继续当成 existing-venv 复用。

    装包标记（工作台包/语音引擎）一并清掉——包都在这个 venv 里，venv 没了标记
    的 ok 就不算数；改名不行（被占用）才退而整目录删除，仍不行留给后续重建覆盖。
    """
    for name in ("workspace-packages.json", "asr-engine.json"):
        try:
            (venv.parent / name).unlink()
        except OSError:
            pass
    stamp = time.strftime("%Y%m%d-%H%M%S")
    try:
        venv.rename(venv.with_name(f"{venv.name}.broken-{stamp}"))
        return
    except OSError:
        pass
    try:
        shutil.rmtree(venv)
    except OSError:
        pass


def ensure_python_venv(user_data: Path) -> dict:
    venv = user_data / "runtime" / "python-venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if py.exists():
        if _venv_healthy(py):
            return {"ok": True, "path": str(py), "mode": "existing-venv"}
        # 半成品 venv（后台引导建 venv 时被中断）：挪开后按下面流程重建/回落随包 Python
        _quarantine_venv(venv)

    base = bundled_executable("python", user_data)
    launcher = str(base) if base else sys.executable

    # 已装齐核心依赖时直接用当前解释器（开发环境/内置全量 Python）。
    # 不用 importlib.util.find_spec 粗查：残缺 websockets 目录是 namespace 包，
    # find_spec 也会返回真，必须实际 import 一遍（与 existing-venv 同一把尺子）。
    if launcher == sys.executable and _venv_healthy(Path(launcher)):
        return {"ok": True, "path": launcher, "mode": "current-python"}

    venv.parent.mkdir(parents=True, exist_ok=True)
    code, out = _run([launcher, "-m", "venv", str(venv)], timeout=300)
    if code != 0 or not py.exists():
        return {"ok": False, "path": launcher, "mode": "venv-failed", "error": out[-500:]}

    offline = WHEELS_DIR.is_dir() and any(WHEELS_DIR.glob("*.whl"))
    core_req = RUNTIME_ROOT / "requirements.txt"

    # 核心依赖必须成功；离线缺包时允许联网补齐（含换公共镜像）
    code, out, index = _pip_install_any(py, [core_req], offline)
    if code != 0:
        return {"ok": False, "path": str(py), "mode": "pip-failed", "error": out[-500:]}
    if not _venv_healthy(py):
        return {"ok": False, "path": "", "mode": "venv-unhealthy",
                "error": "pip 安装完成但 import 核心依赖失败"}
    return {"ok": True, "path": str(py), "pipIndex": index,
            "mode": "created-venv-offline" if offline else "created-venv"}


def ensure_workspace_venv(base: Path, user_data: Path) -> Path | None:
    """工作台解释器：--system-site-packages 继承随包 Python 已装好的核心依赖，
    只把工作台包落到用户目录，既不写安装目录也省掉重装 agentscope。"""
    venv = user_data / "runtime" / "python-venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if py.exists():
        if _venv_healthy(py):
            return py
        _quarantine_venv(venv)
    if not base.exists() or not _venv_healthy(base):
        # 传进来的 base 可能正是刚被挪走的半成品 venv：换回随包 Python 来建
        bundled = bundled_executable("python", user_data)
        if bundled is not None and bundled.exists():
            base = bundled
    venv.parent.mkdir(parents=True, exist_ok=True)
    _run([str(base), "-m", "venv", "--system-site-packages", str(venv)], timeout=300)
    return py if py.exists() else None


def _app_owned(py: Path, user_data: Path) -> bool:
    """只往应用自有的解释器里装东西：随包目录或用户目录，开发机全局 Python 除外。"""
    p = str(py).lower()
    return p.startswith(str(BUNDLED).lower()) or p.startswith(str(user_data).lower())


def install_workspace_packages(user_data: Path, python: str = "") -> dict:
    """工作台常用包：装不上只降级本地沙箱的扩展能力，不影响对话与工具执行。

    随包 Python 已自带核心依赖时 ensure_python_venv 走 current-python，不会建 venv；
    此时若只认 userData 的 venv 路径，这一步永远报 no-venv，工作台包形同虚设。
    """
    py = user_data / "runtime" / "python-venv" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python")
    ws_req = RUNTIME_ROOT / "workspace-requirements.txt"
    marker = user_data / "runtime" / "workspace-packages.json"
    if not py.exists() or not _venv_healthy(py):
        base = Path(python) if python else bundled_executable("python", user_data)
        if not base or not Path(base).exists():
            return {"ok": False, "mode": "no-venv"}
        if not _app_owned(Path(base), user_data):
            return {"ok": True, "mode": "skipped-foreign-python"}
        made = ensure_workspace_venv(Path(base), user_data)
        if made is None:
            return {"ok": False, "mode": "venv-failed"}
        py = made
    if not ws_req.is_file():
        return {"ok": True, "mode": "not-configured"}
    done = _marker_done(marker, ws_req)
    if done:
        return done
    offline = WHEELS_DIR.is_dir() and any(WHEELS_DIR.glob("*.whl"))
    code, out, index = _pip_install_any(py, [ws_req], offline)
    result = {"ok": code == 0, "mode": "installed",
              "source": str(ws_req), "pipIndex": index,
              "requirements_sha": _sha(ws_req),
              "error": "" if code == 0 else out[-400:]}
    _mark(marker, result)
    return result


def _sha(p: Path) -> str:
    import hashlib
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _marker_done(marker: Path, ws_req: Path) -> dict | None:
    """同一份清单已经装成就别再重装（含装失败后的重试：失败允许重来一次）。"""
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("ok") and data.get("requirements_sha") == _sha(ws_req):
        return {"ok": True, "mode": "already-installed"}
    return None


def install_asr_engine(user_data: Path, python: str = "") -> dict:
    """本地语音档的引擎（faster-whisper）：装不上只让「离线转写」不可用，不影响对话。

    为什么不塞进 requirements.txt：它带 ctranslate2 / onnxruntime / av 几十 MB，
    每个人首次启动都为它空等不值得；界面点「安装本地引擎」时才走这一步，
    与工作台包同一套离线优先 + 联网回落 + 标记文件防重装的规矩。
    装的目标必须是 sidecar 自己跑的那个解释器（main.ts 用 userData/runtime/python-venv）。
    """
    py = user_data / "runtime" / "python-venv" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not py.exists() or not _venv_healthy(py):
        base = Path(python) if python else bundled_executable("python", user_data)
        if not base or not Path(base).exists():
            return {"ok": False, "mode": "no-venv"}
        # 只往应用自有的解释器里装：开发机全局 Python 一律放过
        if not _app_owned(Path(base), user_data):
            return {"ok": False, "mode": "foreign-python"}
        made = ensure_workspace_venv(Path(base), user_data)
        if made is None:
            return {"ok": False, "mode": "venv-failed"}
        py = made
    marker = user_data / "runtime" / "asr-engine.json"
    if not ASR_REQ.is_file():
        return {"ok": False, "mode": "no-requirements"}
    done = _marker_done(marker, ASR_REQ)
    if done:
        return done
    offline = WHEELS_DIR.is_dir() and any(WHEELS_DIR.glob("*.whl"))
    code, out, index = _pip_install_any(py, [ASR_REQ], offline)
    result = {"ok": code == 0, "mode": "installed", "source": str(ASR_REQ),
              "pipIndex": index,
              "requirements_sha": _sha(ASR_REQ),
              "error": "" if code == 0 else out[-400:]}
    _mark(marker, result)
    return result


def ensure_npm(user_data: Path) -> dict:
    """校验随包 npm/npx 工具链是否到位（随包目录与已释放副本都算）。"""
    roots = [BUNDLED / "node", user_data / "runtime" / "node"]
    for root in roots:
        if os.name == "nt":
            npm, npx = root / "npm.cmd", root / "npx.cmd"
        else:
            npm, npx = root / "bin" / "npm", root / "bin" / "npx"
        cli = root / "node_modules" / "npm" / "bin" / "npm-cli.js"
        if npm.is_file() and npx.is_file() and cli.is_file():
            return {"ok": True, "npm": str(npm), "npx": str(npx),
                    "mode": "bundled" if str(root).startswith(str(BUNDLED)) else "unpacked",
                    "error": ""}
    return {"ok": False, "npm": "", "npx": "", "mode": "missing",
            "error": "随包 Node 工具链缺少 npm/npx，请重新执行 prepare_offline_runtime.py"}


def ensure_node(user_data: Path) -> dict:
    exe = bundled_executable("node", user_data)
    if exe:
        mode = "bundled" if str(exe).startswith(str(BUNDLED)) else "unpacked"
        return {"ok": True, "path": str(exe), "mode": mode}
    system = shutil.which("node")
    if system:
        return {"ok": True, "path": system, "mode": "system"}
    return {"ok": False, "path": "", "mode": "missing",
            "error": "未找到 Node.js；打包时请将 node.exe 放入 resources/runtime/node"}


def ensure_workspace(user_data: Path) -> dict:
    sys.path.insert(0, str(RUNTIME_ROOT))
    os.environ["DRAGON_USER_DATA"] = str(user_data)
    from core import config
    config.ensure_dirs()
    return {"ok": True, "workspace": str(config.WORKSPACE)}


def _emit(payload: dict) -> None:
    print(f"{MARKER}=" + json.dumps(payload, ensure_ascii=False), flush=True)


def main() -> None:
    user_data = Path(os.environ.get("DRAGON_USER_DATA") or
                     (Path(os.environ.get("APPDATA", str(Path.home()))) / "DRAGON-AI-DESKTOP"))
    stage = (os.environ.get("DRAGON_BOOTSTRAP_STAGE") or "all").strip().lower()
    result: dict = {"stage": stage, "userData": str(user_data),
                    "bundle": {"root": str(BUNDLED),
                               "python": _copy_runtime_bundle("python", user_data),
                               "node": _copy_runtime_bundle("node", user_data),
                               "offlineWheels": WHEELS_DIR.is_dir() and any(WHEELS_DIR.glob("*.whl"))}}

    core: dict = {"workspace": ensure_workspace(user_data)}
    core["python"] = ensure_python_venv(user_data)
    core["node"] = ensure_node(user_data)
    core["npm"] = ensure_npm(user_data)
    result["core"] = core
    if stage in ("core", "all"):
        # 兼容旧字段名：Electron 与联调脚本还按 python/node/npm 读
        result.update({k: core[k] for k in ("python", "node", "npm")})
    if stage in ("workspace", "all"):
        result["workspacePackages"] = install_workspace_packages(
            user_data, str(core["python"].get("path") or ""))
    if stage in ("asr", "all"):
        # 本地语音引擎单独一档：由界面按需触发，不在首启动链路上
        result["asrEngine"] = install_asr_engine(user_data,
                                                 str(core["python"].get("path") or ""))
    _emit(result)
    if stage == "core" and core["python"].get("ok"):
        # 工作台包留个后台触发的口子：sidecar 起来后自己调 --stage workspace
        pass


if __name__ == "__main__":
    main()
