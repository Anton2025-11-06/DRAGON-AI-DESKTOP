# -*- coding: utf-8 -*-
"""会话引导：把排队中的消息作为新增信息注入当前运行轮次的模型上下文。

对齐 agentscope 的 reminder 机制（``InboxMiddleware`` / ``HintBlock`` /
``HintBlockEvent``）：

* 生产端：``GUIDANCE.push(turn_id, text)`` 把 ``<system-reminder>`` 文本放进
  该轮次的 inbox；
* 消费端：``GuidanceMiddleware.on_reasoning`` 在每次模型推理前 drain inbox，
  把 HintBlock 追加到 ``agent.state.context`` 最后一条 assistant 消息，
  并 yield 一条 ``HintBlockEvent``；
* runner 把该事件转成 ``turn.nudge`` SSE 帧（与云端 AutonomyGuard 同口径），
  前端在时间线上显示「会话引导」。

因此「引导会话」不是新开一轮对话，也不是打断当前轮次，而是让正在执行的
agentscope ReAct 循环在下一次模型调用时就把这条信息当作新增上下文。
"""
from __future__ import annotations

import asyncio
from typing import Any, AsyncGenerator, Callable

from agentscope.event import HintBlockEvent
from agentscope.message import AssistantMsg, HintBlock
from agentscope.middleware import MiddlewareBase

GUIDANCE_SOURCE = '{"label": "User", "sublabel": "Session Guidance"}'

GUIDANCE_HINT = (
    "<system-reminder>用户在会话进行中补充了以下新增信息，请把它纳入当前任务的"
    "上下文，并据此校准后续判断与动作（这不是要你重新开始一轮对话，也不要原样"
    "转述这段提醒）：\n{text}\n</system-reminder>"
)


class GuidanceInbox:
    """按 turn_id 分桶的进程内 inbox，供 on_reasoning 消费。"""

    def __init__(self) -> None:
        self._items: dict[str, list[dict]] = {}
        self._lock = asyncio.Lock()

    async def push(self, turn_id: str, text: str, queue_id: str = "") -> bool:
        if not turn_id or not text.strip():
            return False
        async with self._lock:
            self._items.setdefault(turn_id, []).append(
                {"queueId": queue_id, "text": text.strip()},
            )
        return True

    async def drain(self, turn_id: str, max_count: int = 20) -> list[dict]:
        async with self._lock:
            items = self._items.pop(turn_id, [])
            if len(items) > max_count:
                self._items[turn_id] = items[max_count:]
                items = items[:max_count]
            return items

    def pending(self, turn_id: str) -> int:
        return len(self._items.get(turn_id, []))

    def clear(self, turn_id: str) -> None:
        self._items.pop(turn_id, None)


GUIDANCE = GuidanceInbox()


class GuidanceMiddleware(MiddlewareBase):
    """推理前 drain 引导 inbox，注入 HintBlock 到 agent.state.context。"""

    def __init__(self, turn_id: str) -> None:
        self.turn_id = turn_id

    async def on_reasoning(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., AsyncGenerator],
    ) -> AsyncGenerator[Any, None]:
        entries = await GUIDANCE.drain(self.turn_id)
        if entries:
            blocks = [
                HintBlock(source=GUIDANCE_SOURCE,
                          hint=GUIDANCE_HINT.format(text=e["text"]))
                for e in entries
            ]
            ctx = agent.state.context
            if (ctx and ctx[-1].role == "assistant"
                    and ctx[-1].name == agent.name):
                ctx[-1].content.extend(blocks)
            else:
                ctx.append(AssistantMsg(
                    id=agent.state.reply_id,
                    name=agent.name,
                    content=list(blocks),
                ))
            for entry, block in zip(entries, blocks):
                yield HintBlockEvent(
                    reply_id=agent.state.reply_id,
                    block_id=block.id,
                    source=block.source,
                    hint=block.hint,
                    metadata={"guidance": True, "queueId": entry["queueId"]},
                )
        async for evt in next_handler(**input_kwargs):
            yield evt
