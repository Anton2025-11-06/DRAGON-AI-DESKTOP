# -*- coding: utf-8 -*-
"""连续发送对话队列（桌面端独有）：SQLite 持久化 + 按会话串行执行 + 会话引导。

- 用户可在上一轮执行中连续发送，后续消息进入 ``chat_queue`` 排队；
- 队列可拖拽排序、编辑、删除；当前轮终态（完成/失败/中断）后移出本轮消息
  并自动取下一条执行，失败不滞留、不阻塞后续消息；
- 「引导会话」不新开轮次，而是把排队消息以 ``<system-reminder>`` HintBlock
  注入当前运行轮次的 agentscope 上下文（见 guidance.py）。

本地模式由 ``TurnRunner`` 执行；云端模式调用云端 ``/api/harness/chat``，
轮次终态由前端通知 ``/queue/complete`` 后继续出队。
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Optional

from . import db, events
from .cloud_client import CloudClient
from .guidance import GUIDANCE

log = logging.getLogger("dragon.desktop.queue")


class QueueManager:
    def __init__(self) -> None:
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        # AskUser 挂起：本轮已跑掉、停在「等人作答」，答复到达即放行
        self._waiting: set[int] = set()

    def lock(self, session_id: int) -> asyncio.Lock:
        return self._locks[session_id]

    # ---------------- 快照与广播 ----------------

    def snapshot(self, session_id: int) -> dict:
        items = db.queue_list(session_id)
        running = next((i for i in items if i["status"] == db.QUEUE_RUNNING), None)
        return {"items": items,
                "activeTurnId": running["turnId"] if running else None,
                "running": bool(running), "mode": running["mode"] if running else None,
                "waiting": session_id in self._waiting}

    async def broadcast(self, session_id: int) -> None:
        await events.publish_session(session_id, events.EVT_QUEUE_CHANGED,
                                     self.snapshot(session_id))

    # ---------------- 入队 / 出队 ----------------

    async def enqueue(self, session_id: int, payload: dict) -> dict:
        """连续发送入口：写入队列；若当前空闲则立即启动轮次。"""
        message = str(payload.get("message") or "").strip()
        if not message:
            raise ValueError("消息不能为空")
        async with self.lock(session_id):
            # 这条消息本身往往就是 AskUser 的答复 → 解除挂起暂停，正常接续出队
            self._waiting.discard(session_id)
            item = db.queue_insert(
                session_id, message, payload.get("mounts") or {},
                payload.get("attachments") or [], payload.get("modelId"),
                payload.get("orchMode") or "single",
                int(payload.get("orchConfigId") or 0),
                payload.get("mode") or "local",
                payload.get("cloudSessionId"),
            )
            await self._pump(session_id)
            return db.queue_row(item["id"]) or item

    async def _pump(self, session_id: int) -> None:
        """会话内严格串行：有运行轮次 / 等人作答就什么都不做，否则启动队首。"""
        if session_id in self._waiting or db.queue_running(session_id):
            await self.broadcast(session_id)
            return
        nxt = next((i for i in db.queue_list(session_id)
                    if i["status"] == db.QUEUE_QUEUED), None)
        if not nxt:
            await self.broadcast(session_id)
            return
        try:
            if nxt["mode"] == "cloud":
                await self._start_cloud(session_id, nxt)
            else:
                await self._start_local(session_id, nxt)
        except Exception as e:  # noqa: BLE001
            log.exception("queue start failed: %s", nxt["id"])
            # 启动失败也直接移除该项，不滞留成「失败」卡住后面的消息
            db.queue_delete(nxt["id"])
            await events.publish_session(session_id, "queue.error",
                                         {"queueId": nxt["id"], "error": str(e)})
            await self._pump(session_id)
            return
        await self.broadcast(session_id)

    async def _start_local(self, session_id: int, item: dict) -> None:
        from .runner import run_turn_async  # 延迟导入，避免 runner ↔ queue 循环
        turn = db.create_turn(session_id, item["message"], item["modelId"],
                              item["mounts"], item["attachments"],
                              item["orchMode"], item["orchConfigId"])
        turn_id = turn["turnId"]
        db.queue_update(item["id"], status=db.QUEUE_RUNNING, turnId=turn_id)
        payload = {"message": item["message"], "modelId": item["modelId"],
                   "mounts": item["mounts"], "attachments": item["attachments"],
                   "orchMode": item["orchMode"], "orchConfigId": item["orchConfigId"]}
        asyncio.create_task(run_turn_async(turn_id, session_id, payload))

    async def _start_cloud(self, session_id: int, item: dict) -> None:
        body = {"sessionId": item["cloudSessionId"] or session_id,
                "message": item["message"], "mounts": item["mounts"],
                "attachments": item["attachments"]}
        for key, val in (("modelId", item["modelId"]),
                         ("orchMode", item["orchMode"]),
                         ("orchConfigId", item["orchConfigId"])):
            if val:
                body[key] = val
        result = await CloudClient().chat(body)
        turn_id = (result or {}).get("turnId") if isinstance(result, dict) else None
        if not turn_id:
            raise RuntimeError("云端 chat 未返回 turnId")
        db.queue_update(item["id"], status=db.QUEUE_RUNNING, turnId=turn_id)

    async def complete(self, session_id: int, turn_id: str,
                       status: str = "COMPLETED", waiting: bool = False) -> dict:
        """轮次终态：移出本轮消息，自动接续下一条排队消息。

        无论完成、失败还是中断，本轮消息都已消费完（结果/错误已落在对话消息与
        轮次记录里）：直接移出队列，不保留失败项、不暂停队列——失败后发新消息
        立即执行，不会被上一条失败卡住。
        waiting=True 是 AskUser 挂起：本轮没失败，只是停在「等人作答」，
        需暂停出队等用户提交答复（enqueue）后再放行。
        """
        async with self.lock(session_id):
            item = db.queue_by_turn(turn_id)
            if item:
                db.queue_delete(item["id"])
            GUIDANCE.clear(turn_id)
            if waiting:
                self._waiting.add(session_id)
                await self.broadcast(session_id)
                return self.snapshot(session_id)
            await self._pump(session_id)
            return self.snapshot(session_id)

    async def resume(self, session_id: int) -> dict:
        """手动放行：解除 AskUser 等待暂停并继续出队（保留接口兼容旧前端）。"""
        async with self.lock(session_id):
            self._waiting.discard(session_id)
            await self._pump(session_id)
            return self.snapshot(session_id)

    # ---------------- 队列编辑 ----------------

    async def reorder(self, session_id: int, ids: list[str]) -> dict:
        async with self.lock(session_id):
            db.queue_reorder(session_id, ids)
            await self.broadcast(session_id)
            return self.snapshot(session_id)

    async def edit(self, session_id: int, queue_id: str, message: str) -> Optional[dict]:
        async with self.lock(session_id):
            item = db.queue_row(queue_id)
            if not item or item["sessionId"] != session_id:
                return None
            if item["status"] == db.QUEUE_RUNNING:
                raise ValueError("执行中的消息不能编辑")
            db.queue_update(queue_id, message=message.strip())
            await self.broadcast(session_id)
            return db.queue_row(queue_id)

    async def remove(self, session_id: int, queue_id: str) -> bool:
        async with self.lock(session_id):
            item = db.queue_row(queue_id)
            if not item or item["sessionId"] != session_id:
                return False
            if item["status"] == db.QUEUE_RUNNING:
                raise ValueError("执行中的消息不能删除，请先停止当前轮次")
            ok = db.queue_delete(queue_id)
            await self.broadcast(session_id)
            return ok

    async def clear(self, session_id: int) -> dict:
        async with self.lock(session_id):
            for item in db.queue_list(session_id):
                if item["status"] != db.QUEUE_RUNNING:
                    db.queue_delete(item["id"])
            await self.broadcast(session_id)
            return self.snapshot(session_id)

    # ---------------- 引导会话（agentscope reminder 注入） ----------------

    async def guide(self, session_id: int, queue_id: str) -> dict:
        async with self.lock(session_id):
            item = db.queue_row(queue_id)
            if not item or item["sessionId"] != session_id:
                return {"ok": False, "error": "排队消息不存在"}
            running = db.queue_running(session_id)
            if not running or not running["turnId"]:
                return {"ok": False, "error": "没有运行中的任务，引导需要注入到正在执行的任务上下文"}
            if running["mode"] != "local":
                return {"ok": False, "error": "会话引导仅在本地 harness 模式可用"}
            ok = await GUIDANCE.push(running["turnId"], item["message"], queue_id)
            if not ok:
                return {"ok": False, "error": "引导内容为空"}
            db.queue_delete(queue_id)
            await events.publish_session(session_id, "queue.guided", {
                "queueId": queue_id, "turnId": running["turnId"],
                "message": item["message"]})
            await self.broadcast(session_id)
            return {"ok": True, "turnId": running["turnId"],
                    "pendingHints": GUIDANCE.pending(running["turnId"])}

    # ---------------- 启动恢复 ----------------

    async def recover_all(self) -> None:
        """sidecar 重启：清掉旧版遗留的 FAILED 滞留项，把残留 RUNNING 退回 QUEUED 并重新泵一次。"""
        # 旧版「失败滞留队列等继续」留下的 FAILED 行已无意义，启动时清掉
        db.execute("DELETE FROM chat_queue WHERE status=?", (db.QUEUE_FAILED,))
        for row in db.query("SELECT DISTINCT session_id FROM chat_queue"):
            sid = int(row["session_id"])
            running = db.queue_running(sid)
            if running:
                if running["mode"] == "cloud":
                    # 云端轮次是否完成未知，不重复投递，直接丢弃已提交项
                    db.queue_delete(running["id"])
                else:
                    turn = db.turn_row(running["turnId"] or "")
                    if not turn or turn["status"] not in (
                            db.TURN_RUNNING, db.TURN_INTERRUPTING):
                        db.queue_update(running["id"], status=db.QUEUE_QUEUED,
                                        turnId=None)
            await self._pump(sid)


MANAGER = QueueManager()


async def on_turn_finished(turn_id: str, status: str, waiting: bool = False) -> None:
    """TurnRunner finally 钩子：本地轮次终态后接续队列。"""
    item = db.queue_by_turn(turn_id)
    if item:
        await MANAGER.complete(int(item["sessionId"]), turn_id, status, waiting)
