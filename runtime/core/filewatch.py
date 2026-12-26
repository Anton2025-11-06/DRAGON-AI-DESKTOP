# -*- coding: utf-8 -*-
"""工作区文件监视（对齐 WorkBuddy FileWatchService / fileWatch:changed）。

交付物预览打开期间，前端通过 SSE 订阅这个流：
- 文件在智能体写入过程中不断变化（Write/Edit/Bash 重定向/脚本增量写）时，
  每次签名（mtime_ns + size）变化推一帧 changed，预览页据此实时刷新内容；
- 文件还没创建时也持续观察，出现后立刻推 created；
- 文件被删除推 unavailable，前端保留上次内容并给出提示，而不是清空报错。

轮询而非 fs.watch：Windows 上文件被占用或「写临时文件再 rename」的原子替换
很容易让 ReadDirectoryChangesW 丢事件；250ms 一次的 stat 签名对比零依赖、
不漏事件，开销也只是一次 stat 系统调用。节流间隔对齐 WorkBuddy 的 120ms。
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import AsyncIterator

POLL_INTERVAL = 0.25
HEARTBEAT_EVERY = 12.0


def signature(p: Path) -> tuple[int, int] | None:
    """文件签名：(mtime_ns, size)；不存在/不可读返回 None。"""
    try:
        st = p.stat()
    except OSError:
        return None
    if not p.is_file():
        return None
    return (st.st_mtime_ns, st.st_size)


def _payload(kind: str, path: str, sig: tuple[int, int] | None,
             nonce: int, reason: str = "") -> dict:
    data: dict = {
        "type": kind,
        "path": path,
        "exists": sig is not None,
        "nonce": nonce,
        "ts": int(time.time() * 1000),
    }
    if sig is not None:
        data["size"] = sig[1]
        data["mtimeMs"] = sig[0] // 1_000_000
    if reason:
        data["reason"] = reason
    return data


def _sse(data: dict) -> str:
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


async def watch_stream(path: str, resolved: Path, is_disconnected) -> AsyncIterator[str]:
    """无限 SSE 生成器：初始快照 → changed 推送 → 注释型 keepalive。

    ``is_disconnected`` 由路由传入（Starlette Request），每次轮询顺便检测，
    客户端关掉预览标签后协程能及时退出，不留下后台轮询任务。
    """
    sig = signature(resolved)
    nonce = 0
    yield _sse(_payload("watch", path, sig, nonce))
    last_beat = time.monotonic()
    while True:
        if await is_disconnected():
            return
        await asyncio.sleep(POLL_INTERVAL)
        cur = signature(resolved)
        if cur != sig:
            prev = sig
            sig = cur
            nonce += 1
            if cur is None:
                reason = "unavailable"
            elif prev is None:
                reason = "created"
            else:
                reason = "modified"
            yield _sse(_payload("changed", path, sig, nonce, reason))
            last_beat = time.monotonic()
        elif time.monotonic() - last_beat >= HEARTBEAT_EVERY:
            last_beat = time.monotonic()
            yield ": keepalive\n\n"
