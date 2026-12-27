# -*- coding: utf-8 -*-
"""本地轮次事件总线（SSE 帧协议与云端 harness_pubsub 完全同源）。

云端：arq worker → Redis Pub/Sub → FastAPI SSE；
桌面：本地 runner asyncio Task → 进程内队列 → FastAPI SSE。

帧形状保持 ``data: {"type","turnId","ts",...payload}\\n\\n``，终态集合
{turn.completed, turn.failed, turn.interrupted} 一致——因此桌面端与云端模式
可以共用同一份前端 SSE 消费逻辑。
"""
from __future__ import annotations

import asyncio
import itertools
import json
import time
from collections import defaultdict
from typing import Any, AsyncIterator, Optional

from . import db

EVT_TURN_STARTED = "turn.started"
EVT_TEXT_DELTA = "text.delta"
EVT_THINKING_DELTA = "thinking.delta"
EVT_TOOL_STARTED = "tool.started"
EVT_TOOL_COMPLETED = "tool.completed"
EVT_TOOL_RESULT_COMPLETED = "tool.result.completed"
EVT_MODEL_COMPLETED = "model.completed"
EVT_TURN_USAGE = "turn.usage"
EVT_TURN_ARTIFACTS = "turn.artifacts"
EVT_TURN_LINKS = "turn.links"
EVT_TURN_NUDGE = "turn.nudge"
EVT_TURN_MCP_AUTH = "turn.mcp_auth"
EVT_TURN_COMPLETED = "turn.completed"
EVT_TURN_FAILED = "turn.failed"
EVT_TURN_INTERRUPTED = "turn.interrupted"
# 桌面端扩展帧（会话级，不是 turn 级）：队列快照变化
EVT_QUEUE_CHANGED = "queue.changed"
# 空闲心跳帧：工具长时间执行时 turn 流没有增量帧下发，前端会误判断流并弹
# 「事件流长时间无响应」。必须发真正的 data 帧——「: keepalive」注释不会触发
# EventSource 的 onmessage，前端的 lastFrameAt 无法被重置。
EVT_TURN_KEEPALIVE = "turn.keepalive"

TERMINAL_EVENT_TYPES = {EVT_TURN_COMPLETED, EVT_TURN_FAILED, EVT_TURN_INTERRUPTED}

# 每个订阅者一条独立队列：同一轮次/会话可能有多个连接短暂并存（断线重连、重开会话），
# 共享队列会让多个消费者互相抢帧，每个订阅者都只拿到一部分帧
_SUBSCRIBERS: dict[str, set[asyncio.Queue]] = defaultdict(set)
_BUFFERS: dict[str, list[dict]] = defaultdict(list)
_MAX_BUFFER = 10000
# 会话级事件同样按订阅者分发，前端常驻订阅用于连续发送队列的实时同步
_SESSION_SUBSCRIBERS: dict[int, set[asyncio.Queue]] = defaultdict(set)
# 全局单调递增帧序号：buffer 补发与实时队列可能有重叠，订阅端按 seq 去重
_EVENT_SEQ = itertools.count(1)


def _event_dict(event_type: str, turn_id: str, payload: Optional[dict]) -> dict:
    return {"type": event_type, "turnId": turn_id, "seq": next(_EVENT_SEQ),
            "ts": int(time.time() * 1000), **(payload or {})}


def sse_frame(event_type: str, turn_id: str, payload: Optional[dict] = None) -> str:
    return "data: " + json.dumps(_event_dict(event_type, turn_id, payload),
                                 ensure_ascii=False, default=str) + "\n\n"


async def publish(turn_id: str, event_type: str, payload: Optional[dict] = None) -> None:
    item = _event_dict(event_type, turn_id, payload)
    buf = _BUFFERS[turn_id]
    buf.append(item)
    if len(buf) > _MAX_BUFFER:
        del buf[: len(buf) - _MAX_BUFFER]
    for q in list(_SUBSCRIBERS.get(turn_id, ())):
        q.put_nowait(item)


def get_buffer(turn_id: str) -> list[dict]:
    return list(_BUFFERS.get(turn_id, []))


async def publish_session(session_id: int, event_type: str,
                          payload: Optional[dict] = None) -> None:
    """会话级事件（队列增删改、轮次起止），供前端常驻 SSE 订阅。"""
    item = {"type": event_type, "sessionId": session_id,
            "ts": int(time.time() * 1000), **(payload or {})}
    for q in list(_SESSION_SUBSCRIBERS.get(session_id, ())):
        q.put_nowait(item)


async def subscribe_session(session_id: int, snapshot: dict) -> AsyncIterator[str]:
    """先给一份当前快照，再持续推送队列变化；带注释型 keepalive。"""
    first = {"type": EVT_QUEUE_CHANGED, "sessionId": session_id,
             "ts": int(time.time() * 1000), **snapshot}
    q: asyncio.Queue = asyncio.Queue()
    subs = _SESSION_SUBSCRIBERS[session_id]
    subs.add(q)
    try:
        yield "data: " + json.dumps(first, ensure_ascii=False, default=str) + "\n\n"
        while True:
            try:
                item = await asyncio.wait_for(q.get(), timeout=15.0)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            yield "data: " + json.dumps(item, ensure_ascii=False, default=str) + "\n\n"
    finally:
        subs.discard(q)
        if not subs:
            _SESSION_SUBSCRIBERS.pop(session_id, None)


async def subscribe(turn_id: str) -> AsyncIterator[str]:
    """先补发已产生帧（晚订阅者不丢片），再实时消费到终态帧。

    每个订阅者一条独立队列：重连瞬间新旧连接短暂并存、重开会话重新订阅时，
    各收各的帧，不会像共享队列那样互相抢帧导致内容缺失。
    """
    q: asyncio.Queue = asyncio.Queue()
    # 先注册队列再读 buffer：两步之间发布的帧进队列后按 seq 去重，既不漏也不重
    subs = _SUBSCRIBERS[turn_id]
    subs.add(q)
    row = db.turn_row(turn_id)
    sent = 0
    last_seq = 0
    buffered = get_buffer(turn_id)
    try:
        for item in buffered:
            seq = int(item.get("seq") or 0)
            if seq and seq <= last_seq:
                continue
            last_seq = max(last_seq, seq)
            yield "data: " + json.dumps(item, ensure_ascii=False, default=str) + "\n\n"
            sent += 1
            if item.get("type") in TERMINAL_EVENT_TYPES:
                return

        # 进程重启 / 已终态历史轮次：内存 buffer 为空，从 SQLite 回放
        if row and row["status"] in db.TERMINAL_STATUSES:
            if sent == 0:
                async for frame in replay_from_db(turn_id):
                    yield frame
            return

        idle_checks = 0
        while True:
            try:
                item = await asyncio.wait_for(q.get(), timeout=2.0)
            except asyncio.TimeoutError:
                idle_checks += 1
                if idle_checks >= 3:
                    cur = db.turn_row(turn_id)
                    if cur and cur["status"] in db.TERMINAL_STATUSES:
                        if sent == 0:
                            async for frame in replay_from_db(turn_id):
                                yield frame
                        else:
                            # 已经发过缓冲内容：只补终态帧，别把正文整段重放一遍
                            yield _terminal_frame(turn_id, cur)
                        return
                # 每 20s（10 次 * 2s 超时）补发一帧心跳：长时间运行的工具/模型
                # 调用期间没有增量帧，前端靠此帧判定连接仍然存活、不弹超时提示
                if idle_checks % 10 == 0:
                    yield sse_frame(EVT_TURN_KEEPALIVE, turn_id, {})
                continue
            idle_checks = 0
            seq = int(item.get("seq") or 0)
            # buffer 补发过的帧（注册后、读完 buffer 前又进队列的）按 seq 跳过
            if seq and seq <= last_seq:
                continue
            last_seq = max(last_seq, seq)
            yield "data: " + json.dumps(item, ensure_ascii=False, default=str) + "\n\n"
            if item.get("type") in TERMINAL_EVENT_TYPES:
                return
    finally:
        subs.discard(q)
        if not subs:
            _SUBSCRIBERS.pop(turn_id, None)
        # 终态后清理缓冲，避免长时间运行内存增长（按当下真实状态判断，
        # 订阅开始时轮次还在运行也会在收口后被清掉）
        cur = db.turn_row(turn_id)
        if cur and cur["status"] in db.TERMINAL_STATUSES:
            _BUFFERS.pop(turn_id, None)


REPLAY_PREVIEW_MAX = 400
REPLAY_RESULT_MAX = 4000


def _replay_tool_completed(st: dict, calls: list) -> dict:
    """由 TOOL span 回推 tool.completed（与云端 _tool_completed_payload 同形状）。

    tool_label 存的是 purpose，但老行可能只有消息列里有，两边都认一遍。
    """
    call_id = st.get("span_id")
    payload = {"tool": st.get("tool") or "", "toolCallId": call_id,
               "arguments": st.get("arguments")}
    for call in calls:
        if call.get("toolCallId") == call_id and call.get("purpose"):
            payload["purpose"] = call["purpose"]
            break
    else:
        if st.get("tool_label"):
            payload["purpose"] = st["tool_label"]
    return payload


def _replay_tool_result(st: dict) -> dict:
    """由 TOOL span 回推 tool.result.completed（贴云端 tool_result_frame 字段）。"""
    full = st.get("result_text") or ""
    state = st.get("state") or "success"
    payload = {
        "toolCallId": st.get("span_id"), "spanId": st.get("span_id"),
        "tool": st.get("tool"), "toolLabel": st.get("tool_label") or st.get("tool"),
        "state": state, "durationMs": st.get("duration_ms") or 0,
        "resultPreview": full[:REPLAY_PREVIEW_MAX],
        "truncated": len(full) >= REPLAY_RESULT_MAX,
        "sourceCount": len(db.jload(st.get("sources"), []) or []),
        "agent": st.get("agent"), "agentLabel": st.get("agent_label"),
    }
    if st.get("error"):
        payload["error"] = st["error"]
    return payload


def _terminal_frame(turn_id: str, row: dict, summary: Optional[dict] = None) -> str:
    """按轮次行状态生成终态帧（与 replay_from_db 尾部同一口径）。"""
    status = row["status"]
    if status == db.TURN_COMPLETED:
        return sse_frame(EVT_TURN_COMPLETED, turn_id, {"content": row["content"] or ""})
    if status == db.TURN_INTERRUPTED:
        frame = {"reason": row["error"] or "本轮已中断"}
        if summary is None:
            summary = db.jload(row["trace_summary"], {})
        # AskUser 挂起的结构化问题落在 trace_summary：回放也要还原答题表单
        if isinstance(summary, dict):
            for key in ("question", "pendingQuestions"):
                if summary.get(key):
                    frame[key] = summary[key]
            # resumable=False 是有效值，不能按 truthy 过滤
            if isinstance(summary.get("resumable"), bool):
                frame["resumable"] = summary["resumable"]
        return sse_frame(EVT_TURN_INTERRUPTED, turn_id, frame)
    return sse_frame(EVT_TURN_FAILED, turn_id, {"error": row["error"] or "failed"})


async def replay_from_db(turn_id: str) -> AsyncIterator[str]:
    """历史轮次回放（与云端 _replay_finished_turn 同口径：思考 → 工具 → 正文 → 汇总 → 终态）。

    工具行以 trace_steps 为准，``tool_calls`` 列里 span 没记到的调用补发在末尾；
    不做这层去重的话，同一 toolCallId 会先出一行空壳再出一行实体。
    """
    row = db.turn_row(turn_id)
    if row is None:
        yield sse_frame(EVT_TURN_FAILED, turn_id, {"error": "对话轮次不存在"})
        return
    yield sse_frame(EVT_TURN_STARTED, turn_id, {})
    steps = db.query("SELECT * FROM trace_steps WHERE turn_id=? ORDER BY seq", (turn_id,))
    calls = [c for c in db.jload(row["tool_calls"], []) if isinstance(c, dict)]
    emitted: set = set()
    span_thinking = False
    usage = {"inputTokens": 0, "outputTokens": 0, "modelCalls": 0}
    for st in steps:
        if st.get("thinking"):
            span_thinking = True
            yield sse_frame(EVT_THINKING_DELTA, turn_id, {"content": st["thinking"]})
        if st.get("kind") == "MODEL":
            usage["inputTokens"] += st.get("input_tokens") or 0
            usage["outputTokens"] += st.get("output_tokens") or 0
            usage["modelCalls"] += 1
            yield sse_frame(EVT_MODEL_COMPLETED, turn_id, {
                "spanId": st["span_id"], "replyId": st.get("reply_id"),
                "agent": st["agent"], "agentLabel": st["agent_label"],
                "iteration": st["iteration"],
                "modelName": st["model_name"], "inputTokens": st["input_tokens"],
                "outputTokens": st["output_tokens"], "durationMs": st["duration_ms"],
                "error": st.get("error"), "usage": dict(usage)})
        elif st.get("kind") == "TOOL":
            call_id = st.get("span_id")
            emitted.add(call_id)
            yield sse_frame(EVT_TOOL_STARTED, turn_id,
                            {"tool": st.get("tool"), "toolCallId": call_id})
            yield sse_frame(EVT_TOOL_COMPLETED, turn_id,
                            _replay_tool_completed(st, calls))
            yield sse_frame(EVT_TOOL_RESULT_COMPLETED, turn_id,
                            _replay_tool_result(st))
    if row["thinking"] and not span_thinking:
        yield sse_frame(EVT_THINKING_DELTA, turn_id, {"content": row["thinking"]})
    for call in calls:
        if call.get("toolCallId") in emitted:
            continue
        yield sse_frame(EVT_TOOL_STARTED, turn_id,
                        {"tool": call.get("tool"), "toolCallId": call.get("toolCallId")})
        yield sse_frame(EVT_TOOL_COMPLETED, turn_id, call)
    if row["content"]:
        yield sse_frame(EVT_TEXT_DELTA, turn_id, {"content": row["content"]})
    if db.jload(row["artifacts"], []):
        yield sse_frame(EVT_TURN_ARTIFACTS, turn_id,
                        {"artifacts": db.jload(row["artifacts"], [])})
    summary = db.jload(row["trace_summary"], {})
    if summary:
        yield sse_frame(EVT_TURN_USAGE, turn_id, {"summary": summary})
    yield _terminal_frame(turn_id, row, summary)
