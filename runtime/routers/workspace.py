# -*- coding: utf-8 -*-
"""本地工作区文件浏览、读写与 Python/Node.js 代码执行。"""
from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

from core import config, filewatch, site_live, workspace as ws_mod

router = APIRouter(prefix="/workspace", tags=["本地工作区"])

# 静态站点托管（HTML 预览的相对资源）强制的 MIME：Windows 注册表里 .js 经常被
# 标成 text/plain，<script type="module"> 会因 MIME 不对被浏览器直接拒绝执行
SITE_MIME = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
    ".cjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".map": "application/json", ".svg": "image/svg+xml",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif",
    ".ico": "image/x-icon", ".bmp": "image/bmp",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
    ".otf": "font/otf", ".wasm": "application/wasm",
    ".mp4": "video/mp4", ".webm": "video/webm", ".mp3": "audio/mpeg",
    ".wav": "audio/wav", ".ogg": "audio/ogg",
}
NO_STORE = {"Cache-Control": "no-store, max-age=0"}


def _resolve_in_workspace(path: str) -> Path:
    """工作区边界校验：越界 / 非法路径统一抛 ValueError。"""
    root = Path(config.WORKSPACE).resolve()
    try:
        p = Path(path).resolve()
        p.relative_to(root)
    except (ValueError, OSError):
        raise ValueError("越出本地工作区边界")
    return p

def _ok(data=None, message="success"):
    return {"code": 200, "data": data, "message": message}


def _err(message: str):
    return {"code": 400, "data": None, "message": message}


@router.get("/info")
async def runtime_info():
    return _ok(ws_mod.LocalWorkspace().runtime_info())


@router.get("/files")
async def list_files(path: str = ""):
    return _ok(ws_mod.list_dir(path))


@router.get("/file")
async def read_file(path: str, maxBytes: int = 0, max_bytes: int = 0):
    """读取工作区文本文件。

    maxBytes 供交付物预览读取较长源码/CSV（默认沿用 200KB 兼容工作区页）；
    上限在 ws_mod.read_file 里再夹一次，防止恶意调用一次拉爆内存。
    """
    limit = maxBytes or max_bytes
    try:
        if limit:
            return _ok(ws_mod.read_file(path, limit))
        return _ok(ws_mod.read_file(path))
    except ValueError as e:
        return _err(str(e))


@router.get("/raw")
async def read_raw(path: str):
    """按原始字节回传工作区文件：交付物预览里的图片 / PDF / 音视频要靠它。

    文本类走 /file 就够（要的是能直接显示的字符串），但 <img>/<iframe> 只能吃字节流；
    渲染进程 webSecurity 开着，file:// 读不进来，所以必须由 sidecar 以 http 提供。
    边界校验跟 read_file 同一份口径：越出工作区一律拒，目录也不给读。
    预览页在文件写入过程中会带着新的版本参数反复取流，所以一律 no-store。
    """
    try:
        p = _resolve_in_workspace(path)
    except ValueError:
        return _err("越出本地工作区边界")
    if not p.is_file():
        return _err("文件不存在")
    media_type = (SITE_MIME.get(p.suffix.lower())
                  or mimetypes.guess_type(p.name)[0] or "application/octet-stream")
    # 不传 filename：传了 Starlette 会加 Content-Disposition: attachment，
    # <img>/<iframe> 收到附件头就不当内容渲染了
    return FileResponse(str(p), media_type=media_type, headers=NO_STORE)


@router.get("/watch")
async def watch_file(request: Request, path: str):
    """交付物实时监视（SSE）：文件写入过程中每次变化推一帧 changed。

    对齐 WorkBuddy 主进程 FileWatchService + fileWatch:changed：
    轮询 stat 签名（mtime_ns + size）而非 fs.watch，避免 Windows 原子替换丢事件；
    首帧 watch 给出当前快照，之后 changed 携带 reason=created/modified/unavailable。
    """
    try:
        p = _resolve_in_workspace(path)
    except ValueError:
        return _err("越出本地工作区边界")
    if p == Path(config.WORKSPACE).resolve():
        return _err("不支持监视工作区根目录")
    return StreamingResponse(
        filewatch.watch_stream(path, p, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )


@router.get("/site/{file_path:path}")
async def serve_site(request: Request, file_path: str):
    """HTML 交付物的相对资源托管：HTML 预览 iframe 用 <base href> 指向这里。

    渲染进程的 srcdoc iframe 没有同源文件系统，<link href="style.css">、
    <script src="./app.js">、fetch('./data.json') 都必须落到 http 上才能加载。
    目录回落 index.html；任何路径越界一律拒。

    dragonLive=1 时对 html/htm 注入实时刷新客户端：父窗口把新内容 postMessage
    过来，iframe 内增量 morph DOM（详见 core.site_live），对应 WorkBuddy 的
    HTML 实时预览体验。
    """
    try:
        # file_path 是相对工作区的站点路径；绝对路径也交给同一份边界校验拦截
        p = _resolve_in_workspace(str(Path(config.WORKSPACE).resolve() / file_path))
    except ValueError:
        return _err("越出本地工作区边界")
    if p.is_dir():
        p = p / "index.html"
    if not p.is_file():
        return _err("文件不存在")
    suffix = p.suffix.lower()
    if request.query_params.get("dragonLive") == "1" and suffix in (".html", ".htm"):
        try:
            html = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return _err("文件读取失败")
        return HTMLResponse(site_live.inject_live(html), headers=NO_STORE)
    media_type = (SITE_MIME.get(suffix)
                  or mimetypes.guess_type(p.name)[0] or "application/octet-stream")
    return FileResponse(str(p), media_type=media_type, headers=NO_STORE)


@router.post("/file")
async def write_file(body: dict):
    try:
        return _ok(ws_mod.write_file(str(body.get("path") or ""),
                                     str(body.get("content") or "")))
    except ValueError as e:
        return _err(str(e))


@router.delete("/file")
async def delete_file(path: str):
    try:
        return _ok(ws_mod.delete_entry(path))
    except ValueError as e:
        return _err(str(e))


@router.post("/upload")
async def upload_workspace_file(file: UploadFile = File(...), folder: str = Form("attachments")):
    """上传本地附件到工作区（供对话挂载，二进制安全）。"""
    root = (config.WORKSPACE / folder).resolve()
    if config.WORKSPACE.resolve() not in root.parents and root != config.WORKSPACE.resolve():
        return _err("非法目录")
    root.mkdir(parents=True, exist_ok=True)
    name = (file.filename or "file").replace("\\", "/").split("/")[-1]
    dest = root / name
    dest.write_bytes(await file.read())
    return _ok({"name": name, "path": str(dest), "size": dest.stat().st_size})


@router.post("/exec")
async def exec_code(body: dict):
    try:
        res = await ws_mod.LocalWorkspace().exec_code(
            str(body.get("language") or "python"),
            str(body.get("code") or ""),
            float(body.get("timeout") or 60),
        )
        return _ok(res)
    except Exception as e:  # noqa: BLE001
        return _err(str(e))
