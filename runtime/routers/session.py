# -*- coding: utf-8 -*-
"""深度探索会话 / 对话 / SSE 订阅 / 中断 / 链路 / 工具审批（与云端 /api/harness 同源）。"""
from __future__ import annotations

import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from core import db, events
from core.middlewares import APPROVALS
from core.queue import MANAGER

router = APIRouter(prefix="/session", tags=["深度探索-会话"])


@router.post("")
async def create_session(body: dict):
    return {"code": 200, "data": db.create_session(
        title=str(body.get("title") or "新会话"),
        mode=str(body.get("mode") or "local"))}


@router.get("/page")
async def page_sessions(current: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200),
                        title: Optional[str] = None):
    return {"code": 200, "data": db.page_sessions(current, size, title)}


@router.get("/{session_id}")
async def get_session(session_id: int):
    row = db.get_session(session_id)
    return {"code": 200, "data": row} if row else {"code": 400, "message": "会话不存在"}


@router.get("/{session_id}/messages")
async def get_messages(session_id: int):
    return {"code": 200, "data": db.session_messages(session_id)}


@router.patch("/{session_id}")
async def update_session(session_id: int, body: dict):
    ok = db.update_session(session_id, body)
    return {"code": 200, "message": "已保存"} if ok else {"code": 400, "message": "会话不存在"}


@router.delete("/{session_id}")
async def delete_session(session_id: int):
    return {"code": 200, "message": "删除成功"} if db.delete_session(session_id) \
        else {"code": 400, "message": "会话不存在"}


@router.post("/create-turn")
async def create_turn(body: dict):
    """供定时任务/内部调用：仅创建轮次行，不投递执行。"""
    return {"code": 200, "data": db.create_turn(
        int(body["sessionId"]), body["message"], body.get("modelId"),
        body.get("mounts") or {}, body.get("attachments") or [],
        body.get("orchMode") or "single", int(body.get("orchConfigId") or 0))}


chat_router = APIRouter(prefix="/chat", tags=["深度探索-对话"])


@chat_router.post("")
async def send_chat(body: dict):
    session_id = int(body.get("sessionId") or 0)
    if not db.get_session(session_id):
        return {"code": 400, "message": "会话不存在"}
    message = str(body.get("message") or "").strip()
    if not message:
        return {"code": 400, "message": "消息不能为空"}
    mounts = body.get("mounts") or {}
    orch_mode = body.get("orchMode") or "single"
    orch_config_id = int(body.get("orchConfigId") or 0)
    model_id = body.get("modelId")
    if not model_id and not orch_config_id:
        # /chat 只服务本地模式，取本地那一格；拿云端 id 去 local_models 查必然「模型不存在」
        model_id = db.get_setting("activeModelIdLocal") or db.get_setting("activeModelId")
    # 统一走连续发送队列：当前有轮次在跑时自动排队，终态后自动接续。
    # 返回体保持 {turnId} 口径，兼容原有 /chat 调用方（定时任务、冒烟测试）。
    payload = {"sessionId": session_id, "message": message, "modelId": model_id,
               "mounts": mounts, "attachments": body.get("attachments") or [],
               "orchMode": orch_mode, "orchConfigId": orch_config_id,
               "mode": "local"}
    running = db.queue_running(session_id)
    item = await MANAGER.enqueue(session_id, payload)
    turn_id = (running or {}).get("turnId") or item.get("turnId")
    return {"code": 200, "data": {"turnId": turn_id,
                                  "queueId": item["id"], "queued": bool(running)},
            "message": "已排入队列" if running else "任务已提交"}


@chat_router.get("/{turn_id}/subscribe")
async def subscribe_chat(turn_id: str):
    return StreamingResponse(
        events.subscribe(turn_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )


@chat_router.get("/{turn_id}/frames")
async def get_frames(turn_id: str):
    """轮询兜底接口：某些环境 EventSource 代理不稳定时可用它取全量帧。"""
    return {"code": 200, "data": events.get_buffer(turn_id)}


@chat_router.post("/{turn_id}/interrupt")
async def interrupt_chat(turn_id: str):
    ok = db.interrupt_turn(turn_id)
    return {"code": 200, "message": "已请求停止"} if ok \
        else {"code": 400, "message": "轮次不存在或已结束"}


@chat_router.get("/{turn_id}/trace")
async def get_trace(turn_id: str):
    return {"code": 200, "data": db.turn_trace(turn_id)}


approval_router = APIRouter(prefix="/approvals", tags=["工具权限"])


@approval_router.get("")
async def list_approvals(turn_id: Optional[str] = None):
    return {"code": 200, "data": {"items": APPROVALS.pending(turn_id)}}


@approval_router.post("/{approval_id}/decide")
async def decide_approval(approval_id: str, body: dict):
    allow = bool(body.get("allow", False))
    ok = APPROVALS.decide(approval_id, allow)
    return {"code": 200, "message": "已处理"} if ok \
        else {"code": 400, "message": "审批请求不存在或已处理"}
