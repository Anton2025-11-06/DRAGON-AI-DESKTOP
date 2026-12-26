# -*- coding: utf-8 -*-
"""桌面端独有能力：定时任务 CRUD、立即执行与运行历史。"""
from __future__ import annotations

from fastapi import APIRouter

from core import db, scheduler

router = APIRouter(prefix="/tasks", tags=["定时任务"])


def _ok(data=None, message="success"):
    return {"code": 200, "data": data, "message": message}


def _err(message: str):
    return {"code": 400, "data": None, "message": message}


@router.get("")
async def list_tasks():
    rows = db.query("SELECT * FROM tasks ORDER BY id DESC")
    return _ok({"items": [{**r, "enabled": bool(r["enabled"]),
                           "mounts": db.jload(r["mounts_json"], {})} for r in rows]})


@router.post("")
async def save_task(body: dict):
    name = str(body.get("name") or "").strip()
    prompt = str(body.get("prompt") or "").strip()
    cron = str(body.get("cron") or "").strip()
    if not name or not prompt or not cron:
        return _err("名称、提示词与定时规则必填")
    if not scheduler.next_run(cron):
        return _err("定时规则无法解析（支持 every:30m / daily:09:30 / 5段cron）")
    ts = db.now()
    params = (name, prompt, cron, 1 if body.get("enabled", True) else 0,
              str(body.get("mode") or "local"), body.get("modelId"),
              db.jdump(body.get("mounts") or {}),
              str(body.get("orchMode") or "single"),
              body.get("orchConfigId"),
              str(body.get("permissionMode") or "bypass"), ts)
    tid = body.get("id")
    if tid:
        db.execute("UPDATE tasks SET name=?,prompt=?,cron=?,enabled=?,mode=?,model_id=?,"
                   "mounts_json=?,orch_mode=?,orch_config_id=?,permission_mode=?,updated_at=?"
                   " WHERE id=?", params + (tid,))
        row_id = int(tid)
    else:
        row_id = db.execute("INSERT INTO tasks(name,prompt,cron,enabled,mode,model_id,"
                            "mounts_json,orch_mode,orch_config_id,permission_mode,"
                            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            params[:10] + (ts, ts))
    next_run = scheduler.sync_next_run(row_id)
    row = db.query_one("SELECT * FROM tasks WHERE id=?", (row_id,))
    return _ok({**row, "enabled": bool(row["enabled"]),
                "nextRunAt": next_run, "mounts": db.jload(row["mounts_json"], {})}, "已保存")


@router.delete("/{task_id}")
async def delete_task(task_id: int):
    db.execute("DELETE FROM task_runs WHERE task_id=?", (task_id,))
    db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    return _ok(message="已删除")


@router.post("/{task_id}/toggle")
async def toggle_task(task_id: int, body: dict):
    enabled = 1 if body.get("enabled") else 0
    db.execute("UPDATE tasks SET enabled=?, updated_at=? WHERE id=?",
               (enabled, db.now(), task_id))
    scheduler.sync_next_run(task_id)
    return _ok(message="已更新")


@router.post("/{task_id}/run")
async def run_now(task_id: int):
    row = db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not row:
        return _err("任务不存在")
    import asyncio
    asyncio.create_task(scheduler.execute_task(row))
    return _ok(message="已开始执行")


@router.get("/{task_id}/runs")
async def task_runs(task_id: int):
    return _ok({"items": db.query(
        "SELECT * FROM task_runs WHERE task_id=? ORDER BY id DESC LIMIT 30", (task_id,))})
