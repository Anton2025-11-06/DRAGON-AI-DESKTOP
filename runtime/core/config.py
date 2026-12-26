# -*- coding: utf-8 -*-
"""桌面端运行时路径与环境配置。

所有状态落在用户数据目录（Electron app.getPath('userData') 经环境变量传入），
不写系统目录、不依赖 MySQL / Redis / Nacos。
"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "DRAGON-AI-DESKTOP"
DEFAULT_CLOUD_URL = "http://8.146.233.56:12345"
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _default_user_data() -> Path:
    env = os.environ.get("DRAGON_USER_DATA")
    if env:
        return Path(env)
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / APP_NAME
    return Path.home() / ".dragon-ai-desktop"


USER_DATA: Path = _default_user_data().resolve()
WORKSPACE: Path = USER_DATA / "workspace"
SKILLS_DIR: Path = WORKSPACE / "skills"
MEMORY_DIR: Path = WORKSPACE / "Memory"
OUTPUT_DIR: Path = WORKSPACE / "output"
# 云端知识库文档预览缓存（落工作区内，产物预览的 /workspace/file|raw 才能读到）
KB_CACHE_DIR: Path = WORKSPACE / "cloud-kb"
RUNTIME_DIR: Path = USER_DATA / "runtime"
PYTHON_VENV: Path = RUNTIME_DIR / "python-venv"
NODE_DIR: Path = RUNTIME_DIR / "node"
DB_PATH: Path = USER_DATA / "dragon_desktop.db"
HARNESS_PORT = int(os.environ.get("DRAGON_HARNESS_PORT", "17890"))
HARNESS_HOST = os.environ.get("DRAGON_HARNESS_HOST", "0.0.0.0")

# 权限模式：ask = 每次询问 / bypass = 全部放开
PERMISSION_ASK = "ask"
PERMISSION_BYPASS = "bypass"


def ensure_dirs() -> None:
    for p in (USER_DATA, WORKSPACE, SKILLS_DIR, MEMORY_DIR, OUTPUT_DIR, KB_CACHE_DIR, RUNTIME_DIR):
        p.mkdir(parents=True, exist_ok=True)
    readme = WORKSPACE / "README.md"
    if not readme.exists():
        readme.write_text(
            "# DRAGON-AI 本地工作区\n\n"
            "这是桌面端智能体的本地工作目录，按用户隔离并跨会话保留。\n\n"
            "- `skills/`：本地技能仓库（每个技能一个目录，含 SKILL.md）\n"
            "- `Memory/`：agentscope AgenticMemoryMiddleware 的长期记忆库\n"
            "- `output/`：最终交付物目录\n"
            "- `tmp/`：临时文件\n",
            encoding="utf-8",
        )
    (WORKSPACE / "tmp").mkdir(exist_ok=True)


def python_executable() -> str:
    """优先使用自动生成的 venv / 内置 Python，回落当前解释器。"""
    name = "python/python.exe" if os.name == "nt" else "python/bin/python"
    candidates = [
        PYTHON_VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python"),
        bundled_root() / name,   # 随包 python 就地使用，不再拷进 userData
        RUNTIME_DIR / name,
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return os.environ.get("DRAGON_PYTHON", __import__("sys").executable)


def node_executable() -> str:
    """优先使用内置/自动生成的 Node.js，回落系统 node。"""
    name = "node.exe" if os.name == "nt" else "bin/node"
    candidates = [
        NODE_DIR / name,
        bundled_root() / "node" / name,   # 随包 node 就地使用
        RUNTIME_DIR / name,
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return "node"


def _node_roots() -> list[Path]:
    """node 工具链候选根：userData 副本、随包目录（就地用）、旧的 RUNTIME_DIR 副本。"""
    name = "node.exe" if os.name == "nt" else "bin/node"
    return [p.parent for p in (NODE_DIR, bundled_root() / "node", RUNTIME_DIR / "node")
            if (p / name).exists()] or [NODE_DIR]


def npm_executable() -> str:
    for root in _node_roots():
        for c in (root / ("npm.cmd" if os.name == "nt" else "bin/npm"),
                  root / "node_modules" / "npm" / "bin" / "npm-cli.js"):
            if c.exists():
                return str(c)
    return "npm"


def npx_executable() -> str:
    for root in _node_roots():
        for c in (root / ("npx.cmd" if os.name == "nt" else "bin/npx"),
                  root / "node_modules" / "npm" / "bin" / "npx-cli.js"):
            if c.exists():
                return str(c)
    return "npx"


def _looks_bundled(p: Path) -> bool:
    """只认「装过工具链」的目录：runtime 源码目录同名存在，不能当成随包根目录。"""
    return p.is_dir() and any((p / n).is_dir() for n in ("python", "node", "wheels"))


def bundled_root() -> Path:
    """随包内置运行时根目录（与 bootstrap.BUNDLED 同口径）。

    USER_DATA 已挪到 %APPDATA%\\DRAGON-AI-DESKTOP，拿它的父目录去猜安装位置会指到
    APPDATA 上；主进程会把真实落点经 DRAGON_BUNDLED_RUNTIME 传进来，优先用它。
    """
    candidates = [Path(env) if (env := os.environ.get("DRAGON_BUNDLED_RUNTIME")) else None,
                  USER_DATA.parent / "bundled-runtime",
                  PROJECT_ROOT / "resources" / "runtime"]
    for c in candidates:
        if c and _looks_bundled(c):
            return c
    return PROJECT_ROOT / "resources" / "runtime"


def workspace_packages() -> list[str]:
    """工作台常用 pip 依赖清单（供界面与提示词展示）。"""
    p = Path(__file__).resolve().parent.parent / "workspace-requirements.txt"
    if not p.is_file():
        return []
    names = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = line.split(">=")[0].split("==")[0].split("[")[0].strip()
        if name:
            names.append(name)
    return names


def runtime_env() -> dict:
    """注入给 Bash 工具的环境：内置 python/node/npm/npx + 离线 wheels。"""
    env = dict(os.environ)
    py = python_executable()
    nd = node_executable()
    py_bin = str(Path(py).parent)
    node_bin = str(Path(nd).parent)
    npm_global = str(RUNTIME_DIR / "npm-global")
    path_sep = os.pathsep
    existing = env.get("PATH", "")
    env["PATH"] = path_sep.join(dict.fromkeys([py_bin, node_bin, npm_global, existing]))
    env["DRAGON_WORKSPACE"] = str(WORKSPACE)
    env["PYTHONUTF8"] = "1"
    env["PIP_CACHE_DIR"] = str(RUNTIME_DIR / "pip-cache")
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["npm_config_cache"] = str(RUNTIME_DIR / "npm-cache")
    env["npm_config_prefix"] = npm_global
    env["npm_config_update_notifier"] = "false"
    wheels = bundled_root() / "wheels"
    if wheels.is_dir():
        env["PIP_FIND_LINKS"] = str(wheels)  # 工作台内 pip install 优先用离线 wheels
    return env
