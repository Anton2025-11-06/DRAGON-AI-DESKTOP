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
    # 每个任务最新一条 RUNNING 运行记录：前端据此显示真实运行态、停止按钮与运行中明细入口
    running: dict[int, dict] = {}
    for r in db.query("SELECT * FROM task_runs WHERE status='RUNNING' ORDER BY id DESC"):
        running.setdefault(r["task_id"], r)
    return _ok({"items": [{**r, "enabled": bool(r["enabled"]),
                           "mounts": db.jload(r["mounts_json"], {}),
                           "runningRun": running.get(r["id"])} for r in rows]})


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
    tid = body.get("id")
    existing = None
    if tid:
        existing = db.query_one("SELECT * FROM tasks WHERE id=?", (int(tid),))
        if not existing:
            return _err("任务不存在或已删除")

    # 编辑时只在请求体显式带了字段才覆盖，避免「只改个名字」把原配置的模型/挂载/编排/权限重置成默认值
    def pick(key: str, col: str, default):
        if key in body and body.get(key) is not None:
            return body.get(key)
        return existing.get(col) if existing is not None else default

    if "enabled" in body and body.get("enabled") is not None:
        enabled = 1 if body.get("enabled") else 0
    else:
        enabled = int(existing["enabled"]) if existing is not None else 1
    mode = str(pick("mode", "mode", "local"))
    model_id = pick("modelId", "model_id", None)
    if "mounts" in body and body.get("mounts") is not None:
        mounts = body.get("mounts") or {}
    elif existing is not None:
        mounts = db.jload(existing["mounts_json"], {})
    else:
        mounts = {}
    orch_mode = str(pick("orchMode", "orch_mode", "single"))
    orch_config_id = pick("orchConfigId", "orch_config_id", None)
    permission_mode = str(pick("permissionMode", "permission_mode", "bypass"))
    params = (name, prompt, cron, enabled, mode, model_id,
              db.jdump(mounts), orch_mode, orch_config_id, permission_mode, ts)
    if existing is not None:
        row_id = int(existing["id"])
        db.execute("UPDATE tasks SET name=?,prompt=?,cron=?,enabled=?,mode=?,model_id=?,"
                   "mounts_json=?,orch_mode=?,orch_config_id=?,permission_mode=?,updated_at=?"
                   " WHERE id=?", params + (row_id,))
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
    if db.query_one("SELECT id FROM task_runs WHERE task_id=? AND status='RUNNING'", (task_id,)):
        return _err("任务正在运行中，请先停止后再重新执行")
    import asyncio
    asyncio.create_task(scheduler.execute_task(row))
    return _ok(message="已开始执行")


@router.post("/{task_id}/stop")
async def stop_task(task_id: int):
    """停止运行中的任务：把对应轮次置为 INTERRUPTING，runner 的停监视会取消执行并落为已中止。"""
    row = db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not row:
        return _err("任务不存在")
    run = db.query_one("SELECT * FROM task_runs WHERE task_id=? AND status='RUNNING' "
                       "ORDER BY id DESC LIMIT 1", (task_id,))
    if not run:
        return _err("任务当前没有运行中的执行")
    turn_id = run.get("turn_id")
    if not turn_id:
        return _err("执行尚未开始，请稍后重试")
    turn = db.turn_row(turn_id)
    if not turn:
        return _err("执行轮次不存在")
    if turn["status"] == db.TURN_INTERRUPTING:
        return _ok(message="正在停止，请稍候")
    if turn["status"] != db.TURN_RUNNING:
        return _err("执行已结束，请刷新查看结果")
    if not db.interrupt_turn(turn_id):
        return _err("执行已结束，请刷新查看结果")
    return _ok(message="已请求停止，稍候将标记为已中止")


@router.get("/{task_id}/runs")
async def task_runs(task_id: int):
    return _ok({"items": db.query(
        "SELECT * FROM task_runs WHERE task_id=? ORDER BY id DESC LIMIT 30", (task_id,))})
