# -*- coding: utf-8 -*-
"""连续发送对话队列路由：入队 / 排序 / 编辑 / 删除 / 引导 / 会话级 SSE。

独立 ``/queue`` 前缀，避免与 ``/chat/{turn_id}/subscribe`` 的占位符冲突。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from core import db, events
from core.queue import MANAGER

router = APIRouter(prefix="/queue", tags=["连续发送对话队列"])


def _ok(data=None, message: str = "ok"):
    return {"code": 200, "data": data, "message": message}


def _err(message: str, code: int = 400):
    return {"code": code, "data": None, "message": message}


def _sid(session_id: Optional[int]) -> int:
    return int(session_id or 0)


@router.get("")
async def queue_state(sessionId: int = Query(...)):
    return _ok(MANAGER.snapshot(_sid(sessionId)))


@router.get("/subscribe")
async def queue_subscribe(sessionId: int = Query(...)):
    sid = _sid(sessionId)
    return StreamingResponse(
        events.subscribe_session(sid, MANAGER.snapshot(sid)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )


@router.post("")
async def enqueue(body: dict):
    sid = _sid(body.get("sessionId"))
    if not db.get_session(sid) and str(body.get("mode") or "local") == "local":
        return _err("会话不存在")
    try:
        item = await MANAGER.enqueue(sid, body)
    except ValueError as e:
        return _err(str(e))
    return _ok({"queueId": item["id"], "turnId": item.get("turnId"),
                "status": item["status"]}, "已加入对话队列")


@router.post("/reorder")
async def reorder(body: dict):
    sid = _sid(body.get("sessionId"))
    ids = [str(x) for x in (body.get("ids") or [])]
    return _ok(await MANAGER.reorder(sid, ids), "队列顺序已更新")


@router.post("/complete")
async def complete(body: dict):
    """云端模式轮次终态上报（本地模式由 TurnRunner 自动上报）。"""
    sid = _sid(body.get("sessionId"))
    turn_id = str(body.get("turnId") or "")
    if not turn_id:
        return _err("缺少 turnId")
    return _ok(await MANAGER.complete(sid, turn_id,
                                     str(body.get("status") or "COMPLETED"),
                                     waiting=bool(body.get("waiting"))))


@router.post("/clear")
async def clear(sessionId: int = Query(...)):
    return _ok(await MANAGER.clear(_sid(sessionId)), "已清空排队消息")


@router.post("/resume")
async def resume(sessionId: int = Query(...)):
    return _ok(await MANAGER.resume(_sid(sessionId)), "已恢复自动出队")


@router.put("/{queue_id}")
async def edit(queue_id: str, body: dict, sessionId: int = Query(...)):
    try:
        item = await MANAGER.edit(_sid(sessionId), queue_id,
                                  str(body.get("message") or ""))
    except ValueError as e:
        return _err(str(e))
    return _ok(item, "已修改排队消息") if item else _err("排队消息不存在")


@router.delete("/{queue_id}")
async def remove(queue_id: str, sessionId: int = Query(...)):
    try:
        ok = await MANAGER.remove(_sid(sessionId), queue_id)
    except ValueError as e:
        return _err(str(e))
    return _ok({"deleted": ok}, "已删除") if ok else _err("排队消息不存在")


@router.post("/{queue_id}/guide")
async def guide(queue_id: str, sessionId: int = Query(...)):
    result = await MANAGER.guide(_sid(sessionId), queue_id)
    if not result.get("ok"):
        return _err(str(result.get("error") or "引导失败"))
    return _ok(result, "已注入当前会话上下文")
