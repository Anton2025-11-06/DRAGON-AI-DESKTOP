# -*- coding: utf-8 -*-
"""HITL 挂起与恢复（AskUser / 外部执行）：与云端 arq_tasks/tasks/harness.py 同源。

云端口径：一轮跑完若 ``agent.state`` 里还有待答的工具调用（AskUser 这类
``is_external_tool`` 会把调用交回外部执行、自己不动），本轮判为 INTERRUPTED——
不是失败也不是用户点停，而是「在等人答复」。问题文本与结构化选项随
``turn.interrupted`` 帧带出；下一条用户消息被转成 ExternalExecutionResultEvent
回灌给 agentscope，智能体从挂起点继续往下跑。

桌面端此前完全没有这一段：AskUser 一出现就静默收成一轮空回复（状态还是
COMPLETED），而且挂起的 state 被持久化后，下一轮塞的是普通 UserMsg，
agentscope 找不到那个待答调用的结果，会话从这一条起再也发不动。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

log = logging.getLogger("dragon.desktop.hitl")

# 授权确认挂起的「允许」判定词：英文按整词、中文按子串
_CONFIRM_TOKENS = {"y", "yes", "ok", "allow", "confirm", "agree", "go", "continue"}
_CONFIRM_WORDS = ("是", "好", "对", "行", "允许", "同意", "确认", "可以", "继续", "执行")

# 编排流水线的内部调度工具：它们的挂起是等流水线自己回灌执行结果，不是等用户
# 答复（TeamPipeline 的 TeamAssign 等），轮末探测不能把派活 prompt 当问题抛给用户
INTERNAL_TOOLS = {"TeamAssign"}


def _ask_user_name() -> str:
    """AskUser 的工具名（agentscope 自带），拿不到就退回字面量。"""
    try:
        from agentscope.tool import AskUser

        return AskUser.name
    except Exception:  # noqa: BLE001  老版本 agentscope 没这个工具
        return "AskUser"


def is_confirm_reply(message: str) -> bool:
    """判断用户答复是否视为「允许执行」（授权确认挂起的意图解析）。"""
    lowered = (message or "").strip().lower()
    if not lowered:
        return False
    if set(lowered.split()) & _CONFIRM_TOKENS:
        return True
    return any(word in lowered for word in _CONFIRM_WORDS)


def awaiting_question(awaiting: list) -> str:
    """把挂起的待答调用还原成问题文本（挂起提示与前端 question 字段共用）。"""
    tool_call = awaiting[0]
    raw = getattr(tool_call, "input", None) or "{}"
    if tool_call.name == _ask_user_name():
        try:
            questions = json.loads(raw).get("questions") or []
            lines = [str(q.get("question") or "") for q in questions]
            lines = [line for line in lines if line]
            if lines:
                return "\n".join(lines)
        except (ValueError, TypeError, AttributeError):
            pass
    snippet = str(raw).strip()[:200]
    return f"{tool_call.name}({snippet})" if snippet else str(tool_call.name)


def pending_questions(awaiting: list) -> list[dict]:
    """AskUser 挂起 → 结构化待答问题（供前端渲染可填写选项列表）。

    每项折成 ``{question, header, context, options:[{label,description}],
    multiSelect}``。非 AskUser 挂起（授权确认）或入参不合法时返回 []，
    前端退回纯文本回复。
    """
    tool_call = awaiting[0]
    if tool_call.name != _ask_user_name():
        return []
    raw = getattr(tool_call, "input", None) or "{}"
    try:
        questions = json.loads(raw).get("questions") or []
    except (ValueError, TypeError, AttributeError):
        return []
    out: list[dict] = []
    for q in questions:
        if not isinstance(q, dict):
            continue
        q_text = str(q.get("question") or "")
        if not q_text:
            continue
        opts: list[dict] = []
        for o in (q.get("options") or []):
            if not isinstance(o, dict):
                continue
            label = str(o.get("label") or "")
            if not label:
                continue
            opts.append({"label": label,
                         "description": str(o.get("description") or "")})
        # 三种写法都要认：模型传 multiSelect / multiselect，而 agentscope 的
        # AskUserParams 字段名是 multi_select——漏掉最后一个会把多选题画成单选
        multi = q.get("multi_select")
        if multi is None:
            multi = q.get("multiSelect")
        if multi is None:
            multi = q.get("multiselect")
        out.append({"question": q_text,
                    "header": str(q.get("header") or ""),
                    "context": str(q.get("context") or ""),
                    "options": opts, "multiSelect": bool(multi)})
    return out


def is_user_facing(awaiting: list) -> bool:
    """这组挂起调用是否面向用户（AskUser / 授权确认 / 外部执行）。

    内部调度工具（TeamAssign 等）的挂起不面向用户；但结构化的 AskUser 挂起
    一律优先认作用户待答。
    """
    if not awaiting:
        return False
    if pending_questions(awaiting):
        return True
    name = str(getattr(awaiting[0], "name", "") or "")
    return name not in INTERNAL_TOOLS


def awaiting_calls(state: Any, name: str) -> list:
    """安全取某参与者当前挂起的待答调用（异常按无挂起处理）。"""
    try:
        return list(state.get_awaiting_tool_calls(name) or [])
    except Exception:  # noqa: BLE001  agentscope 版本差异不能让收尾崩掉
        log.exception("awaiting probe failed")
        return []


def build_ask_user_metadata(tool_call: Any, message: str) -> dict:
    """AskUser 回灌结果按 AskUserMetadata schema 组装 metadata。

    ``tool.check_external_result`` 会用 jsonschema 校验 metadata：顶层 required
    ["answers"]，每条 answer required ["question"]。写死 ``metadata={}`` 会被挡下
    报 "'answers' is a required property"。非 AskUser 的外部工具没有这条约束。

    答案来源二选一：message 是 {"answers":[...]} 的 JSON（前端结构化答题口）；
    否则把整条消息作为每个待答问题的 other 兜底。
    """
    if tool_call.name != _ask_user_name():
        return {}
    try:
        questions = json.loads(tool_call.input or "{}").get("questions") or []
    except (ValueError, TypeError, AttributeError):
        questions = []

    structured = None
    try:
        parsed = json.loads(message) if message else None
    except (ValueError, TypeError):
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("answers"), list):
        structured = parsed["answers"]

    answers: list = []
    if structured is not None:
        for item in structured:
            if not isinstance(item, dict):
                continue
            selected = item.get("selected")
            if not isinstance(selected, list):
                selected = [str(selected)] if selected not in (None, "") else []
            other = item.get("other")
            answers.append({
                "question": str(item.get("question") or ""),
                "selected": [str(s) for s in selected],
                "other": other if isinstance(other, str) and other else None,
            })
    else:
        for q in questions:
            q_text = str((q or {}).get("question") or "")
            if not q_text:
                continue
            answers.append({"question": q_text, "selected": [], "other": message or None})

    if not answers:
        answers = [{"question": awaiting_question([tool_call]),
                    "selected": [], "other": message or None}]
    return {"answers": answers}


def render_answers(answers: list) -> str:
    """把结构化答案渲染成模型可读文本（每题一行：问题：选项 / 补充）。"""
    lines = []
    for a in answers or []:
        picked = "、".join(a.get("selected") or [])
        other = str(a.get("other") or "")
        val = " / ".join(x for x in (picked, other) if x)
        lines.append(f"{a.get('question', '')}：{val or '（未作答）'}")
    return "\n".join(lines)


def resume_inputs(agent: Any, message: str):
    """上轮挂起的 HITL 待答 → 本轮用户消息转成的恢复事件（无挂起返回 None）。

    一条消息只处理第一个挂起：SUBMITTED 态（AskUser / 外部执行）把消息整体回灌
    为执行结果，待授权态按消息意图给确认结果。答完由 reply_stream 继续驱动。
    """
    from agentscope.event import (
        ConfirmResult, ExternalExecutionResultEvent, UserConfirmResultEvent,
    )
    from agentscope.message import ToolCallState, ToolResultBlock, ToolResultState

    awaiting = agent.state.get_awaiting_tool_calls(agent.name)
    if not awaiting:
        return None
    tool_call = awaiting[0]
    if getattr(tool_call, "state", None) == ToolCallState.SUBMITTED:
        metadata = build_ask_user_metadata(tool_call, message)
        readable = render_answers(metadata.get("answers"))
        return ExternalExecutionResultEvent(
            reply_id=agent.state.reply_id,
            execution_results=[ToolResultBlock(
                id=tool_call.id,
                name=tool_call.name,
                output=readable or message or "（用户未作答）",
                state=ToolResultState.SUCCESS,
                metadata=metadata,
            )],
        )
    return UserConfirmResultEvent(
        reply_id=agent.state.reply_id,
        confirm_results=[ConfirmResult(
            confirmed=is_confirm_reply(message),
            tool_call=tool_call,
            rules=None,
        )],
    )


def pending_payload(target: Optional[tuple]) -> dict:
    """轮末探测：``(agent.state, agent.name)`` 还挂着待答 → 出帧字段。

    返回 ``{"question": str, "pendingQuestions": list}``（无挂起返回 {}）。
    """
    if not target:
        return {}
    state, name = target
    try:
        awaiting = state.get_awaiting_tool_calls(name)
    except Exception:  # noqa: BLE001  agentscope 版本差异不能让收尾崩掉
        log.exception("awaiting probe failed")
        return {}
    if not awaiting:
        return {}
    return {"question": awaiting_question(awaiting),
            "pendingQuestions": pending_questions(awaiting)}


def probe_pending(targets: list) -> dict:
    """轮末探测全部参与者：优先返回面向用户的挂起，找不到再回落任意挂起。

    team 成员挂起 AskUser 时队长同时停在内部 TeamAssign 挂起上；按参与者顺序
    第一个命中会把队长的派活 prompt 截断成问题抛给用户，且拿不到成员的答题选项。
    """
    fallback: dict = {}
    for target in targets or []:
        if not target:
            continue
        state, name = target
        awaiting = awaiting_calls(state, name)
        if not awaiting:
            continue
        payload = {"question": awaiting_question(awaiting),
                   "pendingQuestions": pending_questions(awaiting)}
        if is_user_facing(awaiting):
            return payload
        if not fallback:
            fallback = payload
    return fallback
