# -*- coding: utf-8 -*-
"""DRAGON-AI Desktop 本地 harness runtime（FastAPI sidecar，由 Electron 主进程拉起）。

同源：agentscope 2.x Agent / Toolkit / AgenticMemoryMiddleware / TeamPipeline /
GoalPipeline / SOPEngine，协议与云端 /api/harness/session|chat|subscribe 一致。
差异：SQLite 替代 MySQL/Redis，LocalWorkspace 替代 OpenSandbox。
"""
from __future__ import annotations

import sys
from contextlib import asynccontextmanager

# Windows 下用 ProactorEventLoop，LocalBackend 的 asyncio.create_subprocess_exec 才能跑
if sys.platform.startswith("win"):
    import asyncio
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from core import config, db, queue as queue_mod, scheduler
from core.middlewares import APPROVALS
from core.cloud_client import CloudClient
from routers import asr as asr_router
from routers import computer_use as computer_use_router
from routers import catalog, queue as queue_router, session, tasks, workspace as workspace_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.init_db()
    scheduler.SCHEDULER.start()
    # sidecar 重启后恢复未跑完的排队消息
    await queue_mod.MANAGER.recover_all()
    # 上一进程遗留的工具审批已经无人等待，先落定，免得界面上挂死一张点不动的卡
    APPROVALS.settle_stale()
    yield
    scheduler.SCHEDULER.stop()


app = FastAPI(title="DRAGON-AI Desktop Harness Runtime", version="1.0.0",
              lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origin_regex=".*", allow_credentials=True,
    allow_headers=["*"], allow_methods=["*"],
)


@app.get("/health")
async def health():
    return {"code": 200, "data": {
        "status": "ok", "service": "dragon-desktop-harness",
        "workspace": str(config.WORKSPACE),
        "python": config.python_executable(),
        "node": config.node_executable(),
    }}


@app.post("/knowledge/upload-file")
async def upload_cloud_kb_file(kbId: int = Form(...), file: UploadFile = File(...)):
    """把桌面端本地文件直接上传到云端知识库。"""
    try:
        content = await file.read()
        data = await CloudClient().upload_doc(kbId, file.filename or "upload", content)
        return {"code": 200, "data": data, "message": "已上传到云端知识库"}
    except Exception as e:  # noqa: BLE001
        return {"code": 400, "data": None, "message": str(e)}


app.include_router(session.router)
app.include_router(session.chat_router)
app.include_router(queue_router.router)
app.include_router(session.approval_router)
app.include_router(workspace_router.router)
app.include_router(tasks.router)
app.include_router(catalog.router)
app.include_router(asr_router.router)
app.include_router(computer_use_router.router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=config.HARNESS_HOST, port=config.HARNESS_PORT,
                log_level="info")
