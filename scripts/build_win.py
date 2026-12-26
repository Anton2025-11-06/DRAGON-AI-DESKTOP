# -*- coding: utf-8 -*-
"""一键构建 DRAGON-AI 桌面端 Windows 安装包（NSIS）。

    scripts\\build-win.bat                  # 默认 x64，完整流程
    scripts\\build-win.bat --skip-checks    # 跳过 typecheck / 冒烟测试
    scripts\\build-win.bat --dir            # 只产出免安装目录，快速验证打包
    python scripts/build_win.py --arch ia32 --force-runtime

脚本负责：
  1. 前置检查（Windows / Node / npm / 磁盘空间 / package.json）
  2. 重定向全部临时与缓存目录到项目同级 .cache（规避 C 盘空间不足）
  3. 配置 Electron / electron-builder / npm 国内镜像
  4. 补齐随包内置运行时（Python + Node.js + 离线 wheels，见 prepare_offline_runtime.py）
  5. typecheck → 冒烟测试 → Vite/Electron 构建 → electron-builder 打 NSIS 包
  6. 汇总产物、大小、SHA256 并写 dist/BUILD_INFO.txt

凭据、云地址等运行时配置一律不写入构建产物。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
RUNTIME_SRC = ROOT / "resources" / "runtime"
DEFAULT_CACHE = ROOT.parent / ".cache"  # D:\ai大模型\.cache（复用已下载的 Electron 二进制）

ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"
NPM_REGISTRY = "https://registry.npmmirror.com"
MIN_FREE_BYTES = 3 * 1024 ** 3  # 3 GB

LOG_PATH: Path | None = None


class BuildError(RuntimeError):
    pass


def log(msg: str = "") -> None:
    print(msg, flush=True)
    if LOG_PATH:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(msg + "\n")


def section(title: str) -> None:
    log(f"\n{'=' * 72}\n  {title}\n{'=' * 72}")


def cmd_prefix(exe: str, *args: str) -> list[str]:
    """直接执行 npm.cmd / npx.cmd。

    Python 在 Windows 上可直接启动 .cmd（无需 cmd /c 包装）；包装反而会
    引入引号剥离与 GBK 中文错误提示的编码问题。
    """
    return [exe, *args]


def npm_cmd(*args: str) -> list[str]:
    p = shutil.which("npm.cmd") or shutil.which("npm")
    if not p:
        raise BuildError("未找到 npm，请先安装 Node.js 并把它加入 PATH")
    return cmd_prefix(p, *args)


def npx_cmd(*args: str) -> list[str]:
    p = shutil.which("npx.cmd") or shutil.which("npx")
    if not p:
        raise BuildError("未找到 npx，请先安装 Node.js 并把它加入 PATH")
    return cmd_prefix(p, *args)


def run(title: str, argv: list[str], *, cwd: Path = ROOT, allow_fail: bool = False) -> int:
    log(f"\n>>> {title}")
    log(f"    $ {' '.join(str(a) for a in argv)}")
    t0 = time.time()
    rc = -1
    try:
        proc = subprocess.Popen(
            [str(a) for a in argv], cwd=str(cwd), env=os.environ.copy(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            log("    " + line.rstrip("\r\n"))
        proc.wait()
        rc = proc.returncode
    except KeyboardInterrupt:
        log("    [已中断]")
        raise BuildError("用户中断构建")
    except Exception as exc:  # noqa: BLE001
        log(f"    [执行异常] {type(exc).__name__}: {exc}")
    log(f"<<< 退出码={rc}  耗时={time.time() - t0:.1f}s")
    if rc != 0 and not allow_fail:
        raise BuildError(f"{title} 失败（退出码 {rc}），完整日志：{LOG_PATH}")
    return rc


def mb(n: int | float) -> str:
    return f"{n / 1024 / 1024:.1f} MB"


def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else 0


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 1. 前置检查

def preflight(args: argparse.Namespace) -> dict:
    section("1/7  前置检查")
    if sys.platform != "win32":
        raise BuildError("本脚本只能在 Windows 上构建 Windows 安装包")
    pkg_path = ROOT / "package.json"
    if not pkg_path.is_file():
        raise BuildError(f"缺少 package.json：{pkg_path}")
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    log(f"  项目      : {ROOT}")
    log(f"  版本      : {pkg.get('version')}")
    log(f"  目标架构  : win-{args.arch}  ({'NSIS 安装包' if not args.dir else '免安装目录'})")

    node = shutil.which("node.exe") or shutil.which("node")
    if not node:
        raise BuildError("未找到 node，请先安装 Node.js 并把它加入 PATH")
    ver = subprocess.check_output([node, "-v"], text=True).strip()
    run("node / npm 版本", npm_cmd("--version"))
    log(f"  node      : {ver}")

    cache = Path(args.cache_root).resolve() if args.cache_root else DEFAULT_CACHE
    cache.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(str(cache)).free
    log(f"  缓存根目录: {cache}  (可用 {mb(free)})")
    if free < MIN_FREE_BYTES:
        raise BuildError(f"缓存盘可用空间不足 3 GB（当前 {mb(free)}），"
                         f"请用 --cache-root 换到更大的盘")
    try:
        cfree = shutil.disk_usage("C:\\").free
        log(f"  C 盘可用  : {mb(cfree)}{'  (已重定向临时目录，不影响构建)' if cfree < 1024 ** 3 else ''}")
    except Exception:  # noqa: BLE001
        pass
    return {"pkg": pkg, "cache": cache}


# ---------------------------------------------------------------- 2. 环境重定向

def setup_env(cache: Path) -> None:
    section("2/7  重定向缓存与临时目录 / 配置国内镜像")
    paths = {
        "TEMP": cache / "temp",
        "TMP": cache / "temp",
        "npm_config_cache": cache / "npm",
        "ELECTRON_CACHE": cache / "electron",
        "ELECTRON_BUILDER_CACHE": cache / "electron-builder",
        "PIP_CACHE_DIR": cache / "pip-cache",
        "LOCALAPPDATA": cache / "localappdata",
    }
    for key, p in paths.items():
        p.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(p)
        log(f"  {key:28s} -> {p}")
    mirrors = {
        "ELECTRON_MIRROR": ELECTRON_MIRROR,
        "ELECTRON_BUILDER_BINARIES_MIRROR": BUILDER_BINARIES_MIRROR,
        "npm_config_registry": NPM_REGISTRY,
        "CSC_IDENTITY_AUTO_DISCOVERY": "false",  # 不做代码签名，避免卡在证书发现
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    for key, val in mirrors.items():
        os.environ[key] = val
        log(f"  {key:28s} = {val}")
    # 刻意不重定向 APPDATA：Python 用户级 site-packages（agentscope/pydantic）
    # 位于 %APPDATA%\Python\Python313\site-packages，重定向会让冒烟测试失去依赖。
    # 已通过 ELECTRON_CACHE / ELECTRON_BUILDER_CACHE / npm_config_cache 显式
    # 覆盖大体积缓存，因此不会再把几百 MB 写回 C 盘。
    log("  APPDATA 保持原值，避免丢失 Python 用户级依赖")
    LOG_DIR = cache / "build-logs"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    global LOG_PATH
    LOG_PATH = LOG_DIR / f"build-{datetime.now():%Y%m%d-%H%M%S}.log"
    log(f"  构建日志: {LOG_PATH}")


# ---------------------------------------------------------------- 3. 依赖

def ensure_deps() -> None:
    section("3/7  检查 npm 依赖")
    if not (ROOT / "node_modules" / "electron-builder").is_dir():
        log("  node_modules 缺失，执行 npm install（国内镜像）...")
        run("npm install", npm_cmd("install", "--no-audit", "--no-fund"))
    else:
        log("  node_modules 已就绪")


# ---------------------------------------------------------------- 4. 内置运行时

NODE_TOOLCHAIN = ("npm.cmd", "npx.cmd", "node_modules/npm/bin/npm-cli.js")
REQS = (ROOT / "runtime" / "requirements.txt",
        ROOT / "runtime" / "workspace-requirements.txt")


def _file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""


def _wheels_manifest_ok(wheels: Path) -> bool:
    """离线 wheels 是否与两组依赖清单一致（避免清单变更后漏打包）。"""
    mf = wheels / "manifest.json"
    if not mf.is_file() or not any(wheels.glob("*.whl")):
        return False
    try:
        expect = {"requirements": _file_sha(REQS[0]),
                  "workspaceRequirements": _file_sha(REQS[1])}
        return json.loads(mf.read_text(encoding="utf-8")) == expect
    except Exception:  # noqa: BLE001
        return False


def ensure_bundled_runtime(args: argparse.Namespace) -> None:
    section("4/7  检查随包内置运行时（Python / Node+npm+npx / 离线 wheels）")
    need = {
        "python": RUNTIME_SRC / "python" / "python.exe",
        "node": RUNTIME_SRC / "node" / "node.exe",
    }
    wheels = RUNTIME_SRC / "wheels"
    node_missing = any(not (RUNTIME_SRC / "node" / p).is_file() for p in NODE_TOOLCHAIN)
    wheels_bad = not _wheels_manifest_ok(wheels)
    missing = [k for k, p in need.items() if not p.is_file()]
    if node_missing or not need["node"].is_file():
        missing.append("node 工具链(npm/npx)")
    if wheels_bad:
        missing.append("wheels")
    if args.skip_runtime:
        if missing:
            raise BuildError(f"--skip-runtime 但内置运行时不完整：{missing}")
        log("  跳过（--skip-runtime）")
    elif missing or args.force_runtime:
        log(f"  需准备: {missing or ['强制刷新全部']}")
        argv = [sys.executable, str(SCRIPTS / "prepare_offline_runtime.py")]
        if args.force_runtime:
            argv.append("--force")
        else:
            if "node 工具链(npm/npx)" in missing:
                argv.append("--force-node")
            if "wheels" in missing:
                argv.append("--force-wheels")
        run("prepare_offline_runtime.py", argv)
    else:
        log("  内置运行时已齐备（跳过准备）")
    for name in ("python", "node", "wheels"):
        p = RUNTIME_SRC / name
        log(f"  {name:8s}: {mb(dir_size(p))}  ({len(list(p.rglob('*'))) if p.is_dir() else 0} 项)")
    log(f"  wheels   : {len(list(wheels.glob('*.whl')))} 个离线包  "
        f"(node npm/npx: {'齐备' if not node_missing else '缺失'})")
    for k, p in need.items():
        if not p.is_file():
            raise BuildError(f"内置运行时缺少 {k}：{p}")
    for rel in NODE_TOOLCHAIN:
        if not (RUNTIME_SRC / "node" / rel).is_file():
            raise BuildError(f"内置 Node 工具链缺少 {rel}")
    if not _wheels_manifest_ok(wheels):
        raise BuildError(f"离线 wheels 与依赖清单不一致：{wheels / 'manifest.json'}")


# ---------------------------------------------------------------- 5. 校验

def run_checks(args: argparse.Namespace) -> None:
    section("5/7  代码校验与冒烟测试")
    if args.skip_checks:
        log("  跳过（--skip-checks）")
        return
    run("TypeScript 类型检查", npm_cmd("run", "typecheck"))
    run("本地 harness 冒烟测试", [sys.executable, str(SCRIPTS / "smoke_test.py")])
    run("对话队列 / 会话引导冒烟测试",
        [sys.executable, str(SCRIPTS / "queue_smoke_test.py")])


# ---------------------------------------------------------------- 6. 构建

def build_app(args: argparse.Namespace) -> None:
    section("6/7  前端构建 + electron-builder 打包")
    run("Vite / Electron 构建", npm_cmd("run", "build"))
    eb = ["electron-builder", "--win", f"--{args.arch}"]
    if args.dir:
        eb.append("--dir")
    run("electron-builder 生成 Windows 安装包", npx_cmd("--no-install", *eb))


# ---------------------------------------------------------------- 7. 产物汇总

def collect(args: argparse.Namespace, ctx: dict) -> None:
    section("7/7  构建产物")
    dist = ROOT / "dist"
    exes = sorted(dist.glob("*.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    suffix = "" if args.arch == "x64" else "-" + args.arch
    unpacked = dist / f"win{suffix}-unpacked"
    rows: list[str] = []
    if not exes and not unpacked.is_dir():
        raise BuildError(f"未找到构建产物，请检查日志：{LOG_PATH}")

    for p in exes:
        digest = sha256(p)
        log(f"  安装包  : {p}")
        log(f"  大小    : {mb(p.stat().st_size)}")
        log(f"  SHA256  : {digest}")
        rows.append(f"{p.name}\t{mb(p.stat().st_size)}\tsha256:{digest}")
    if unpacked.is_dir():
        main_exe = unpacked / f"{ctx['pkg']['build']['productName']}.exe"
        log(f"  免安装目录: {unpacked}  ({mb(dir_size(unpacked))})")
        log(f"  主程序    : {main_exe}  {'存在' if main_exe.is_file() else '缺失'}")
        rows.append(f"win-unpacked/\t{mb(dir_size(unpacked))}\t")

    info = [
        f"构建时间  : {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"版本      : {ctx['pkg']['version']}",
        f"目标      : win-{args.arch} / {'dir' if args.dir else 'nsis'}",
        f"缓存根    : {ctx['cache']}",
        f"内置运行时: python {mb(dir_size(RUNTIME_SRC / 'python'))} + "
        f"node {mb(dir_size(RUNTIME_SRC / 'node'))} + "
        f"wheels {mb(dir_size(RUNTIME_SRC / 'wheels'))}",
        f"离线 wheels: {len(list((RUNTIME_SRC / 'wheels').glob('*.whl')))} 个；"
        f"npm/npx: {'已内置' if (RUNTIME_SRC / 'node' / 'npm.cmd').is_file() else '缺失'}",
        f"工作台常用包: {len([l for l in REQS[1].read_text(encoding='utf-8').splitlines() if l.strip() and not l.strip().startswith('#')])} 个"
        "（runtime/workspace-requirements.txt）",
        "",
        *rows,
    ]
    (dist / "BUILD_INFO.txt").write_text("\n".join(info) + "\n", encoding="utf-8")
    log(f"  产物清单: {dist / 'BUILD_INFO.txt'}")
    log(f"  完整日志: {LOG_PATH}")
    log("\n构建完成。可直接分发 dist/ 下的 .exe 安装包。")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="构建 DRAGON-AI Windows 安装包")
    ap.add_argument("--arch", choices=["x64", "ia32", "arm64"], default="x64")
    ap.add_argument("--cache-root", help="缓存/临时目录根（默认项目同级 .cache）")
    ap.add_argument("--skip-checks", action="store_true", help="跳过 typecheck 与冒烟测试")
    ap.add_argument("--skip-runtime", action="store_true", help="跳过内置运行时准备（要求已齐备）")
    ap.add_argument("--force-runtime", action="store_true", help="强制重新准备内置运行时")
    ap.add_argument("--dir", action="store_true", help="只生成免安装目录 win-unpacked")
    args = ap.parse_args()
    try:
        ctx = preflight(args)
        setup_env(ctx["cache"])
        ensure_deps()
        ensure_bundled_runtime(args)
        run_checks(args)
        build_app(args)
        collect(args, ctx)
    except BuildError as exc:
        log(f"\n[构建失败] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
