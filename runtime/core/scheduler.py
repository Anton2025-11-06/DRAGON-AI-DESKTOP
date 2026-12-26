# -*- coding: utf-8 -*-
"""桌面端独有能力：定时任务调度器。

支持三种表达式：
- ``every:30m`` / ``every:2h``：间隔执行；
- ``daily:09:30``：每天定点；
- 5 段标准 cron ``分 时 日 月 周``（支持 *、*/N、数字、逗号列表）。

到期后创建本地会话+轮次，复用同一套 agentscope harness runner 执行，
执行记录写 task_runs，可在界面查看最近运行历史。
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Optional

from . import db
from .runner import run_turn_async

log = logging.getLogger("dragon.desktop.scheduler")


def _match_field(value: int, expr: str, maximum: int) -> bool:
    expr = expr.strip()
    if expr == "*":
        return True
    if "/" in expr:
        base, step = expr.split("/", 1)
        step = int(step)
        if step <= 0:
            return False
        if base != "*":
            start = int(base)
            return value >= start and (value - start) % step == 0
        return value % step == 0
    for part in expr.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if int(a) <= value <= int(b):
                return True
        elif part.isdigit() and int(part) == value:
            return True
    return False


def cron_matches(dt: datetime, expr: str) -> bool:
    fields = expr.split()
    if len(fields) != 5:
        return False
    return (_match_field(dt.minute, fields[0], 59)
            and _match_field(dt.hour, fields[1], 23)
            and _match_field(dt.day, fields[2], 31)
            and _match_field(dt.month, fields[3], 12)
            and _match_field(dt.weekday(), fields[4], 6))


def next_run(expr: str, base: Optional[datetime] = None) -> Optional[datetime]:
    now = base or datetime.now()
    expr = (expr or "").strip()
    if expr.startswith("every:"):
        spec = expr[6:].lower()
        m = re.fullmatch(r"(\d+)([smh])", spec)
        if not m:
            return None
        n, unit = int(m.group(1)), m.group(2)
        delta = {"s": timedelta(seconds=n), "m": timedelta(minutes=n),
                 "h": timedelta(hours=n)}[unit]
        return now + delta
    if expr.startswith("daily:"):
        try:
            hh, mm = map(int, expr[6:].split(":"))
        except ValueError:
            return None
        cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= now:
            cand += timedelta(days=1)
        return cand
    parts = expr.split()
    if len(parts) != 5:
        return None
    # 未来 366 天内按分钟步进找下一个匹配点（秒级无需）
    cand = (now + timedelta(minutes=1)).replace(second=0, microsecond=0)
    for _ in range(366 * 24 * 60):
        if cron_matches(cand, expr):
            return cand
        cand += timedelta(minutes=1)
    return None


def _fmt(dt: Optional[datetime]) -> Optional[str]:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None


def sync_next_run(task_id: int) -> Optional[str]:
    row = db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not row or not row["enabled"]:
        return None
    nr = _fmt(next_run(row["cron"]))
    db.execute("UPDATE tasks SET next_run_at=? WHERE id=?", (nr, task_id))
    return nr


async def execute_task(task: dict) -> None:
    started = db.now()
    # 「立即执行」与 cron 触发共用这条路径：上次运行时间在这里统一写，
    # 否则手动触发后任务卡的「上次」永远是 —（只有 _loop 会写）
    db.execute("UPDATE tasks SET last_run_at=? WHERE id=?", (started, task["id"]))
    run_id = db.execute("INSERT INTO task_runs(task_id,status,started_at) VALUES(?,?,?)",
                        (task["id"], "RUNNING", started))
    try:
        sess = db.create_session(title=f"定时任务：{task['name']}", mode="local")
        turn = db.create_turn(
            sess["id"], task["prompt"], task.get("model_id"),
            db.jload(task.get("mounts_json"), {}), [],
            orch_mode=task.get("orch_mode") or "single",
            orch_config_id=int(task.get("orch_config_id") or 0),
        )
        # create_turn 把完整轮次快照（modelId/mounts/orchMode/orchConfigId/attachments）
        # 存进 USER 行的 mounts 字段；直接复用它，与 /chat 的 payload 同口径
        row = db.query_one("SELECT mounts FROM messages WHERE turn_id=? AND role='USER'",
                           (turn["turnId"],)) or {}
        payload = db.jload(row.get("mounts"), {}) or {}
        payload.update({"message": task["prompt"], "attachments": []})
        await run_turn_async(turn["turnId"], sess["id"], payload)
        assistant = db.turn_row(turn["turnId"])
        status = assistant["status"] if assistant else db.TURN_FAILED
        err = assistant["error"] if assistant else "轮次未创建"
        db.execute("UPDATE task_runs SET status=?, turn_id=?, error=?, finished_at=? WHERE id=?",
                   (status, turn["turnId"], err, db.now(), run_id))
    except Exception as e:  # noqa: BLE001
        log.exception("scheduled task %s failed", task["id"])
        db.execute("UPDATE task_runs SET status='FAILED', error=?, finished_at=? WHERE id=?",
                   (str(e), db.now(), run_id))
    finally:
        sync_next_run(task["id"])


class Scheduler:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            for row in db.query("SELECT id FROM tasks WHERE enabled=1 AND next_run_at IS NULL"):
                sync_next_run(row["id"])
            self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    async def _loop(self) -> None:
        while True:
            try:
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                due = db.query("SELECT * FROM tasks WHERE enabled=1 AND next_run_at IS NOT NULL "
                               "AND next_run_at <= ?", (now,))
                for t in due:
                    # 先推进下次时间，避免同一轮重复触发
                    nr = _fmt(next_run(t["cron"]))
                    db.execute("UPDATE tasks SET next_run_at=?, last_run_at=? WHERE id=?",
                               (nr, now, t["id"]))
                    asyncio.create_task(execute_task(t))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            await asyncio.sleep(10)


SCHEDULER = Scheduler()
