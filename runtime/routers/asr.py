# -*- coding: utf-8 -*-
"""语音输入的四条本地口：现状、录音转写、按需装引擎、下本地模型。

渲染层只负责录音（见 src/api/voice.ts）。厂商地址与 API Key 一律留在本地 SQLite，
由 sidecar 代发请求：密钥不进渲染进程，也不出现在 DevTools 的 Network 面板里。
安装/下载两个动作耗时几十秒到几分钟，一律「起线程 + 回 started」，界面轮询
GET /asr/status 看进展，不给 HTTP 请求吊着。
"""
from __future__ import annotations

from fastapi import APIRouter, File, Form, UploadFile

from core import asr, asr_local, db

router = APIRouter(prefix="/asr", tags=["语音转写"])


def _ok(data=None, message: str = "success"):
    return {"code": 200, "data": data, "message": message}


def _err(message: str):
    return {"code": 400, "data": None, "message": message}


@router.get("/status")
async def status():
    """会走哪条路 + 本地档缺哪一块（远程计划只回名称，不回密钥）。"""
    return _ok(asr.asr_status())


@router.get("/models")
async def list_asr_models():
    """用户勾了「支持语音转写」的模型，外加界面选定的那条。"""
    return _ok({"items": asr.models_marked(),
                "asrModelId": db.get_setting("asrModelId")})


@router.post("/transcribe")
async def transcribe(file: UploadFile = File(...), modelId: int = Form(0)):
    """multipart 收音频 → 转写 → 回文本；失败以 400 + 人话 message 回。"""
    try:
        audio = await file.read()
        result = await asr.transcribe(audio, file.filename or "voice.wav", modelId or None)
        return _ok(result, "已转写")
    except asr.AsrError as e:
        return _err(str(e))
    except Exception as e:  # noqa: BLE001
        return _err(f"语音转写出错：{e}")


@router.post("/engine/install")
async def install_engine():
    """按需把 faster-whisper 装进 sidecar 自己的 venv（先离线 wheels 再联网）。"""
    res = asr_local.install_engine()
    return _ok(res, "已开始安装") if res.get("ok") else _err(res.get("message") or "安装失败")


@router.post("/model/download")
async def download_model(name: str = Form("")):
    """下载 ct2 模型到 userData/runtime/whisper-models/<name>。"""
    res = asr_local.download_model(name)
    return _ok(res, "已开始下载") if res.get("ok") else _err(res.get("message") or "下载失败")
