# -*- coding: utf-8 -*-
"""生成随包内置运行时：Python + Node.js(含 npm/npx) + 两组离线 wheels。

在打包机上运行一次：
    python scripts/prepare_offline_runtime.py
    python scripts/prepare_offline_runtime.py --force-wheels   # 依赖清单变更后重下

产物（随 electron-builder 打入 resources/bundled-runtime）：
    resources/runtime/python/   # 便携 Python（python.exe + Lib + DLLs）
    resources/runtime/node/     # node.exe + npm.cmd/npx.cmd + node_modules/npm|corepack
    resources/runtime/wheels/   # harness 依赖 + 工作台常用 pip 依赖的离线 wheels
    resources/runtime/wheels/.manifest.json  # 依赖清单校验，供构建脚本做增量判断

用户安装桌面端后，bootstrap.py 会把 python/ 与 node/ 展开到 userData/runtime，
再用 wheels/ 离线创建 venv，全程不依赖用户机器预装 Python 或 Node.js。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "resources" / "runtime"
REQ = ROOT / "runtime" / "requirements.txt"
WORKSPACE_REQ = ROOT / "runtime" / "workspace-requirements.txt"
PY_EMBED_URL = "https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip"
NODE_URL = "https://nodejs.org/dist/v22.23.4/node-v22.23.4-win-x64.zip"
WHEELS_INDEX = "https://mirrors.aliyun.com/pypi/simple/"

# Node 发行版中要随包携带的工具链文件（npm.cmd 依赖同目录 node.exe 与 node_modules/npm）
NODE_BIN_FILES = ("npm.cmd", "npx.cmd", "npm", "npx", "npm.ps1", "npx.ps1",
                  "nodevars.bat", "corepack.cmd", "corepack")
NODE_MODULES = ("npm", "corepack")
MANIFEST = "manifest.json"


def _mb(path: Path) -> str:
    if path.is_dir():
        total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    else:
        total = path.stat().st_size if path.exists() else 0
    return f"{total / 1024 / 1024:.1f} MB"


def _download_zip(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {url}")
    urllib.request.urlretrieve(url, dest)


def _digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""


def wheels_manifest() -> dict:
    return {"requirements": _digest(REQ), "workspaceRequirements": _digest(WORKSPACE_REQ)}


def manifest_matches() -> bool:
    mf = TARGET / "wheels" / MANIFEST
    if not mf.is_file() or not any((TARGET / "wheels").glob("*.whl")):
        return False
    try:
        return json.loads(mf.read_text(encoding="utf-8")) == wheels_manifest()
    except Exception:  # noqa: BLE001
        return False


def prepare_python(force: bool = False) -> str:
    dst = TARGET / "python"
    exe = dst / ("python.exe" if os.name == "nt" else "bin/python")
    if exe.exists() and not force:
        print(f"python already bundled: {exe} ({_mb(dst)})")
        return str(exe)
    # 优先复制本机完整 Python 安装（含 Lib/DLLs/venv/ensurepip，便于离线建 venv）
    src = Path(sys.prefix)
    if (src / ("python.exe" if os.name == "nt" else "bin/python3")).exists() and (src / "Lib").exists():
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print(f"copied full python from {src} -> {dst} ({_mb(dst)})")
        return str(exe)

    # 无完整 Python 时下载官方 embeddable 包
    zpath = TARGET / "python-embed.zip"
    _download_zip(PY_EMBED_URL, zpath)
    dst.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as zf:
        zf.extractall(dst)
    zpath.unlink()
    pth = next(dst.glob("python*._pth"), None)
    if pth:
        txt = pth.read_text(encoding="utf-8")
        if "#import site" in txt:
            pth.write_text(txt.replace("#import site", "import site"), encoding="utf-8")
        else:
            pth.write_text(txt + "\nimport site\n", encoding="utf-8")
    print(f"unpacked python embeddable -> {dst} ({_mb(dst)})")
    return str(exe)


def _sync_node_bundle(src: Path, dst: Path) -> None:
    """复制 Node 发行版里的 node.exe + npm/npx 工具链。"""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    exe_name = "node.exe" if os.name == "nt" else "bin/node"
    shutil.copy2(src / exe_name, dst / exe_name)
    for name in NODE_BIN_FILES:
        p = src / name
        if p.is_file():
            shutil.copy2(p, dst / name)
    for name in NODE_MODULES:
        p = src / "node_modules" / name
        if p.is_dir():
            shutil.copytree(p, dst / "node_modules" / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))


def _extract_node_bundle(zpath: Path, dst: Path) -> None:
    """从官方 Node zip 中挑出 node.exe + npm/npx 工具链。"""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as zf:
        names = zf.namelist()
        top = next((n.split("/")[0] for n in names if "/" in n), "")
        prefix = top + "/"
        for n in names:
            if not n.startswith(prefix) or n.endswith("/"):
                continue
            rel = n[len(prefix):]
            keep = (rel == "node.exe" or rel in NODE_BIN_FILES or
                    any(rel.startswith(f"node_modules/{m}/") for m in NODE_MODULES))
            if not keep:
                continue
            out = dst / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(n))
    zpath.unlink()


def prepare_node(force: bool = False) -> str:
    dst = TARGET / "node"
    exe = dst / ("node.exe" if os.name == "nt" else "bin/node")
    npm_cmd = dst / "npm.cmd"
    ready = exe.exists() and (npm_cmd.is_file() or os.name != "nt") and \
        (dst / "node_modules" / "npm" / "bin" / "npm-cli.js").is_file()
    if ready and not force:
        print(f"node toolchain already bundled: {exe} ({_mb(dst)})")
        return str(exe)

    system = shutil.which("node")
    if system and (Path(system).parent / "npm.cmd").is_file():
        _sync_node_bundle(Path(system).parent, dst)
        print(f"copied node toolchain from {Path(system).parent} -> {dst} ({_mb(dst)})")
    else:
        zpath = TARGET / "node.zip"
        _download_zip(NODE_URL, zpath)
        _extract_node_bundle(zpath, dst)
        print(f"unpacked node toolchain -> {dst} ({_mb(dst)})")

    for name in ("npm.cmd", "npx.cmd") if os.name == "nt" else ("bin/npm", "bin/npx"):
        if not (dst / name).is_file():
            print(f"WARNING: missing {name} in bundled node toolchain")
    return str(exe)


def prepare_wheels(python_exe: str, force: bool = False) -> str:
    dst = TARGET / "wheels"
    if not force and manifest_matches():
        print(f"wheels already present and manifest matches: {dst} ({_mb(dst)})")
        return str(dst)
    dst.mkdir(parents=True, exist_ok=True)
    # 增量下载：pip 会跳过目录里已有的 wheel，不做批量删除（避免误删/安全策略拦截）
    cmd = [
        sys.executable, "-m", "pip", "download",
        "--disable-pip-version-check", "--only-binary=:all:",
        "-i", WHEELS_INDEX,
        "--platform", "win_amd64", "--python-version",
        f"{sys.version_info.major}.{sys.version_info.minor}",
        "--implementation", "cp",
        "--abi", f"cp{sys.version_info.major}{sys.version_info.minor}",
        "-d", str(dst), "-r", str(REQ), "-r", str(WORKSPACE_REQ),
    ]
    print("downloading wheels:", " ".join(cmd))
    subprocess.run(cmd, check=True)
    (dst / MANIFEST).write_text(json.dumps(wheels_manifest(), indent=2), encoding="utf-8")
    print(f"wheels ready: {dst} ({_mb(dst)}, "
          f"{len(list(dst.glob('*.whl')))} wheels)")
    return str(dst)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="重新复制/下载全部内置运行时")
    ap.add_argument("--force-node", action="store_true", help="强制重新复制 Node 工具链")
    ap.add_argument("--force-wheels", action="store_true", help="强制重新下载离线 wheels")
    args = ap.parse_args()
    TARGET.mkdir(parents=True, exist_ok=True)
    py = prepare_python(args.force)
    prepare_node(args.force or args.force_node)
    prepare_wheels(py, args.force or args.force_wheels)
    print(f"\nDONE bundled runtime: {TARGET} ({_mb(TARGET)})")


if __name__ == "__main__":
    main()
