# -*- coding: utf-8 -*-
"""桌面端智能体中间件（与云端 harness_middlewares 同源）+ 工具权限审批闸门。

- AutonomyGuard：任务清单未走完时用纯文本收尾 → 压掉 ReplyEndEvent 再推一轮；
- ToolErrorRecovery：工具批次异常自愈续跑；
- ApprovalMiddleware：「每次询问」模式下在工具执行前挂起，等桌面端 UI 放行/拒绝。
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Optional

from agentscope.event import HintBlockEvent, ReplyEndEvent, ReplyFinishedReason
from agentscope.message import (
    DataBlock, HintBlock, TextBlock, ToolCallBlock, ToolCallState,
    ToolResultBlock, ToolResultState,
)
from agentscope.middleware import MiddlewareBase
from agentscope.tool import ToolBase, ToolChunk, ToolMiddlewareBase

from . import db
from .prompts import CONTINUE_NUDGE_HINT

UNFINISHED_TASK_STATES = ("pending", "in_progress")
NUDGE_SOURCE = '{"label": "System", "sublabel": "Autonomy Guard"}'
TOOL_RECOVERY_SOURCE = '{"label": "System", "sublabel": "Tool Recovery"}'
MAX_TOOL_RECOVERIES = 3


class AutonomyGuard(MiddlewareBase):
    def __init__(self, max_nudges: int = 3) -> None:
        self.max_nudges = max_nudges
        self._nudges = 0

    async def on_reply(self, agent, input_kwargs, next_handler):
        saw_tool_call = False
        async for item in next_handler():
            if type(item).__name__.startswith("ToolCall"):
                saw_tool_call = True
            if (isinstance(item, ReplyEndEvent)
                    and item.finished_reason == ReplyFinishedReason.COMPLETED
                    and saw_tool_call and self._should_nudge(agent)):
                self._nudges += 1
                unfinished = self._unfinished_count(agent)
                hint = CONTINUE_NUDGE_HINT.format(unfinished=unfinished,
                                                  nudge=self._nudges,
                                                  max_nudges=self.max_nudges)
                block = HintBlock(source=NUDGE_SOURCE, hint=hint)
                agent.state.append_context(agent.name, [block])
                try:
                    agent.state.cur_iter = min(agent.state.cur_iter,
                                               agent.react_config.max_iters - 1)
                except (AttributeError, TypeError):
                    pass
                yield HintBlockEvent(
                    reply_id=item.reply_id, block_id=block.id,
                    source=NUDGE_SOURCE, hint=hint,
                    metadata={"nudge": self._nudges, "max_nudges": self.max_nudges,
                              "unfinished": unfinished},
                )
                continue
            yield item

    def _should_nudge(self, agent) -> bool:
        return self._nudges < self.max_nudges and self._unfinished_count(agent) > 0

    @staticmethod
    def _unfinished_count(agent) -> int:
        try:
            tasks = agent.state.tasks_context.tasks
        except AttributeError:
            return 0
        return sum(1 for t in tasks if getattr(t, "state", None) in UNFINISHED_TASK_STATES)


def _flatten_exception(e: BaseException, depth: int = 0) -> str:
    if isinstance(e, BaseExceptionGroup):
        subs = " | ".join(_flatten_exception(x, depth + 1) for x in e.exceptions)
        return f"{type(e).__name__}: {e} [{subs}]"
    cause = ""
    if isinstance(e, Exception) and e.__cause__ is not None and depth < 3:
        cause = f" <- caused by {_flatten_exception(e.__cause__, depth + 1)}"
    return f"{type(e).__name__}: {str(e).strip() or repr(e)}{cause}"


def _write_failed_tool_results(agent, detail: str) -> int:
    ctx = getattr(agent.state, "context", None) or []
    if not ctx:
        return 0
    last = ctx[-1]
    if getattr(last, "role", None) != "assistant" or getattr(last, "name", None) != agent.name:
        return 0
    content = getattr(last, "content", None) or []
    finished = {b.id for b in content if isinstance(b, ToolResultBlock)}
    pending = [b for b in content if isinstance(b, ToolCallBlock) and b.id not in finished]
    note = ("<system-reminder>上述工具调用因运行时内部错误未能完成（非你的逻辑问题）："
            f"{detail}。请换一种方式或调整参数后重试。</system-reminder>")
    for call in pending:
        call.state = ToolCallState.FINISHED
        content.append(ToolResultBlock(id=call.id, name=call.name, output=note,
                                       state=ToolResultState.ERROR))
    return len(pending)


class ToolErrorRecovery(MiddlewareBase):
    def __init__(self, max_recoveries: int = MAX_TOOL_RECOVERIES) -> None:
        self.max_recoveries = max_recoveries
        self._recoveries = 0

    async def on_reply(self, agent, input_kwargs, next_handler):
        resumed = False
        while True:
            try:
                gen = next_handler(inputs=None) if resumed else next_handler()
                async for item in gen:
                    yield item
                return
            except (BaseExceptionGroup, Exception) as e:  # noqa: BLE001
                detail = _flatten_exception(e)
                if self._recoveries >= self.max_recoveries:
                    raise
                closed = _write_failed_tool_results(agent, detail)
                if closed == 0:
                    raise
                self._recoveries += 1
                hint = f"部分工具调用异常，已让智能体自行修复并重试（第 {self._recoveries}/{self.max_recoveries} 次）。"
                yield HintBlockEvent(
                    reply_id=agent.state.reply_id,
                    block_id=HintBlock(source=TOOL_RECOVERY_SOURCE, hint=hint).id,
                    source=TOOL_RECOVERY_SOURCE, hint=hint,
                    metadata={"nudge": self._recoveries,
                              "max_nudges": self.max_recoveries, "unfinished": closed},
                )
                resumed = True


# ==================== 电脑操控截图控量：只留最新一张 ====================

OMITTED_SCREENSHOT_TEXT = "[较早的电脑操控截图已省略：以最新一张截图为准]"


def _is_image_block(block: Any) -> bool:
    if not isinstance(block, DataBlock):
        return False
    source = getattr(block, "source", None)
    return str(getattr(source, "media_type", "") or "").startswith("image/")


def prune_old_screenshots(agent: Any, keep: int = 1) -> int:
    """上下文里只保留最新 keep 张工具结果图片，其余换成一行占位文本，返回替换数。

    电脑操控每步都会带回一张带坐标网格的截图；历史截图对下一步已无用，却要占
    大量 base64 token（每张几万 token），留着会让上下文迅速膨胀。只动
    ToolResultBlock.output 里的图片块，用户自己发的附件图片不受影响。
    """
    ctx = getattr(getattr(agent, "state", None), "context", None) or []
    hits: list[tuple[list, int]] = []
    for msg in ctx:
        content = getattr(msg, "content", None)
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, ToolResultBlock):
                continue
            output = getattr(block, "output", None)
            if not isinstance(output, list):
                continue
            for i, item in enumerate(output):
                if _is_image_block(item):
                    hits.append((output, i))
    keep_n = max(0, int(keep))
    if len(hits) <= keep_n:
        return 0
    stale = hits if keep_n == 0 else hits[: len(hits) - keep_n]
    removed = 0
    for output, idx in reversed(stale):
        output[idx] = TextBlock(text=OMITTED_SCREENSHOT_TEXT)
        removed += 1
    return removed


class PruneOldScreenshots(MiddlewareBase):
    """每次模型推理前裁剪电脑操控历史截图：上下文只保留最新 keep 张。"""

    def __init__(self, keep: int = 1) -> None:
        self.keep = max(0, int(keep))

    async def on_reasoning(self, agent: Any, input_kwargs: dict, next_handler: Callable):
        try:
            prune_old_screenshots(agent, self.keep)
        except Exception:  # noqa: BLE001
            pass
        async for item in next_handler(**input_kwargs):
            yield item


# ==================== 工具权限审批（每次询问） ====================

class ApprovalManager:
    """挂起的工具授权请求表，桌面端通过 HTTP 轮询/决策。"""

    def __init__(self) -> None:
        self._pending: dict[str, dict] = {}
        self._events: dict[str, asyncio.Event] = {}

    async def request(self, turn_id: str, tool: str, arguments: dict,
                      purpose: str, on_request: Optional[Callable] = None) -> str:
        approval_id = db.new_id()
        db.execute(
            "INSERT INTO approvals(id,turn_id,tool,arguments,purpose,status,created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (approval_id, turn_id, tool, db.jdump(arguments), purpose, "PENDING", db.now()),
        )
        evt = asyncio.Event()
        self._pending[approval_id] = {"event": evt, "decision": None}
        self._events[approval_id] = evt
        if on_request:
            await on_request({"id": approval_id, "turnId": turn_id, "tool": tool,
                              "purpose": purpose, "arguments": arguments})
        return approval_id

    def decide(self, approval_id: str, allow: bool) -> bool:
        decision = "ALLOW" if allow else "DENY"
        item = self._pending.get(approval_id)
        if not item:
            # 内存表里没有：可能是重复点击（协程已经取走并 pop 了），也可能是
            # sidecar 重启后遗留的 PENDING 行。前者库里早已落定，回 False 让前端
            # 提示「已处理」；后者必须就地落定，否则那张审批卡永远点不动、也关不掉。
            row = db.query_one("SELECT status FROM approvals WHERE id=?", (approval_id,))
            if not row or row["status"] != "PENDING":
                return False
            db.execute("UPDATE approvals SET status=?, decided_at=? WHERE id=?",
                       (decision, db.now(), approval_id))
            return True
        item["decision"] = decision
        db.execute("UPDATE approvals SET status=?, decided_at=? WHERE id=?",
                   (decision, db.now(), approval_id))
        item["event"].set()
        return True

    def settle_stale(self) -> int:
        """把上一个进程遗留的 PENDING 审批落定，返回处理条数。

        等待它的协程已经随进程一起没了，再挂着只会让对话页出现一张无法回答的
        权限确认卡（GET /approvals 每次都把它带回来）。与 queue.recover_all 同口径：
        重启后先把残留状态收拾干净，再对外服务。
        """
        rows = db.query("SELECT id FROM approvals WHERE status='PENDING'")
        for r in rows:
            db.execute("UPDATE approvals SET status='INTERRUPTED', decided_at=? WHERE id=?",
                       (db.now(), r["id"]))
        return len(rows)

    async def wait(self, approval_id: str, timeout: float = 600.0) -> str:
        item = self._pending.get(approval_id)
        if not item:
            return "DENY"
        try:
            await asyncio.wait_for(item["event"].wait(), timeout=timeout)
        except asyncio.TimeoutError:
            db.execute("UPDATE approvals SET status='TIMEOUT', decided_at=? WHERE id=?",
                       (db.now(), approval_id))
            return "DENY"
        finally:
            self._pending.pop(approval_id, None)
            self._events.pop(approval_id, None)
        return item["decision"] or "DENY"

    def pending(self, turn_id: Optional[str] = None) -> list[dict]:
        rows = db.query("SELECT * FROM approvals WHERE status='PENDING'")
        if turn_id:
            rows = [r for r in rows if r["turn_id"] == turn_id]
        return [{"id": r["id"], "turnId": r["turn_id"], "tool": r["tool"],
                 "purpose": r["purpose"], "arguments": db.jload(r["arguments"], {}),
                 "createdAt": r["created_at"]} for r in rows]


APPROVALS = ApprovalManager()


class ApprovalMiddleware(ToolMiddlewareBase):

    def __init__(self, turn_id: str, on_request: Optional[Callable] = None):
        self.turn_id = turn_id
        self.on_request = on_request

    async def on_tool_call(self, tool: ToolBase, input_kwargs: dict,
                           next_handler: Callable[..., AsyncGenerator]):
        args = {k: v for k, v in (input_kwargs or {}).items()
                if k not in ("purpose", "description")}
        purpose = str((input_kwargs or {}).get("purpose")
                      or (input_kwargs or {}).get("description") or "")
        approval_id = await APPROVALS.request(self.turn_id, tool.name, args,
                                              purpose, self.on_request)
        decision = await APPROVALS.wait(approval_id)
        if decision != "ALLOW":
            yield ToolChunk(
                content=[TextBlock(text=f"用户拒绝执行工具 {tool.name}，请改用更保守的方式。")],
                state=ToolResultState.ERROR,
            )
            return
        async for chunk in next_handler(**input_kwargs):
            yield chunk


# ==================== 并行工具调用：同文件写操作串行 ====================
#
# agentscope 按 tool.is_concurrency_safe 把一条回复里的工具调用分批：并发安全的合成
# 一个并发批次并行跑，其余按顺序一批一个。Write / Edit 默认非并发安全，于是
# 「一次回复写 5 个文件」退化成 5 个串行批次，只能一个一个写。
# 这里把 Write / Edit 标成并发安全（见 agent.build_toolkit），再用一把按路径分的锁
# 兜住唯一真正的冲突：两条调用写同一个文件时，后者会拿前者写入前的快照做 diff，
# 静默丢改。不同路径各拿各的锁，照旧并行。

_PATH_LOCKS: dict[str, asyncio.Lock] = {}
_PATH_LOCKS_MAX = 128


def _lock_key(file_path: Any) -> str:
    text = str(file_path or "").strip()
    if not text:
        return ""
    try:
        # 相对路径也 resolve：Write("a.txt") 与 Write(workdir/a.txt) 是同一个文件
        text = str(Path(text).expanduser().resolve())
    except (OSError, RuntimeError, ValueError):
        pass
    # NTFS 大小写不敏感：A.txt 与 a.txt 是同一个文件，锁也得是同一把
    return text.lower() if os.name == "nt" else text


def _path_lock(key: str) -> asyncio.Lock:
    lock = _PATH_LOCKS.get(key)
    if lock is None:
        # 锁表只增不减会把长会话的内存吃在文件路径上，超上限先把已释放的掉
        if len(_PATH_LOCKS) >= _PATH_LOCKS_MAX:
            for stale in [k for k, v in _PATH_LOCKS.items() if not v.locked()][:32]:
                _PATH_LOCKS.pop(stale, None)
        lock = _PATH_LOCKS.setdefault(key, asyncio.Lock())
    return lock


class PathLockMiddleware(ToolMiddlewareBase):
    """同一文件的写操作排队，不同文件仍并行。

    挂在 Write / Edit 中间件链的最内层（审批之后）：等用户点授权的工夫不占锁。
    """

    async def on_tool_call(self, tool: ToolBase, input_kwargs: dict,
                           next_handler: Callable[..., AsyncGenerator]):
        key = _lock_key((input_kwargs or {}).get("file_path"))
        if not key:
            async for chunk in next_handler(**input_kwargs):
                yield chunk
            return
        async with _path_lock(key):
            async for chunk in next_handler(**input_kwargs):
                yield chunk
