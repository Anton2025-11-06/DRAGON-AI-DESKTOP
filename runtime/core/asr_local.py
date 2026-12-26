# -*- coding: utf-8 -*-
"""本地语音档：随包 faster-whisper（CPU + int8）就地转写，不联网、不出机器。

存在理由：远程自动档要求那把 key 背后的厂商有 ASR 型号（moonshot/deepseek 就没有），
而且断网即哑。WorkBuddy 那类「装完就能语音、跟选哪个大模型无关」靠的正是一条独立的
本地 ASR 通道，这一档就是它的对等物。

两处刻意的设计：
1. **不进核心安装清单**。faster-whisper 带 ctranslate2 / onnxruntime / av，几十 MB，
   为它拖慢每个人的首次启动不划算。引擎与模型都做成按需安装（bootstrap ``--stage asr``
   + 模型下载），缺了就在 status 里说清缺哪一块，由界面给一键入口 —— 静默降级比报错更坏。
2. **喂 numpy 而不是文件路径**。渲染层已经把音频封成 16k 单声道 PCM16 WAV，本机用
   stdlib 的 wave 就能读，不必落临时文件，也不依赖 ffmpeg 在不在 PATH 上。
   解不动的输入（浏览器降级时的 webm/ogg）才退回 faster-whisper 自带的解码器。
"""
from __future__ import annotations

import asyncio
import io
import os
import threading
import wave
from pathlib import Path
from typing import Any, Optional

from . import config, db

DEFAULT_MODEL = "base"
MODELS = ("tiny", "base", "small", "medium")
# 国内直连 huggingface.co 多半不通：默认走镜像，用户在设置里填了就以用户为准
DEFAULT_HF_ENDPOINT = "https://hf-mirror.com"
# whisper 的输出字形跟着 prompt 走：不喂一句简体中文样例，base/small 这类小模型会把整句
# 吐成繁体（实测同一份音频出「納台服務器…64G內存」6 个繁体字，加这句归零，耗时还略降）。
ZH_SIMPLIFIED_PROMPT = "以下是简体中文的普通话转写。"

_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, Any] = {}


class AsrLocalError(Exception):
    """本地档不可用 / 转写失败：message 同样直接进 toast。"""


def model_root() -> Path:
    return config.RUNTIME_DIR / "whisper-models"


def installed_models() -> list[str]:
    root = model_root()
    if not root.is_dir():
        return []
    out = []
    for name in MODELS:
        d = root / name
        if (d / "model.bin").is_file():
            out.append(name)
    for d in sorted(root.iterdir()):
        if d.is_dir() and (d / "model.bin").is_file() and d.name not in out:
            out.append(d.name)
    return out


def wanted_model() -> str:
    return str(db.get_setting("whisperModel", DEFAULT_MODEL) or DEFAULT_MODEL)


def _importable() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _engine_marker() -> dict:
    p = config.RUNTIME_DIR / "asr-engine.json"
    if not p.is_file():
        return {}
    try:
        import json
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def status() -> dict:
    """界面据此决定麦克风点了是录音、是「先装本地引擎」还是「先下模型」。"""
    models = installed_models()
    wanted = wanted_model()
    return {
        "modelDir": str(model_root()),
        "engineReady": _importable(),
        "engineInstall": _engine_marker(),
        "engineTask": db.get_setting("whisperEngineTask", {}) or {},
        "models": models,
        "wanted": wanted,
        "modelReady": wanted in models or bool(models),
        "ready": _importable() and bool(models),
        "downloading": db.get_setting("whisperDownload", {}) or {},
        "reason": ("" if (models and _importable()) else
                   ("还没下载本地语音模型" if _importable() else
                    "本地语音引擎未安装（faster-whisper）")),
    }


def _pcm16_to_array(data: bytes):
    """16k 单声道 PCM16 WAV 字节 → float32 数组；不是这个形状就回 None。"""
    frames, channels = b"", 0
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            if w.getnchannels() > 2 or w.getsampwidth() != 2:
                return None
            channels = w.getnchannels()
            frames = w.readframes(w.getnframes())
    except (OSError, wave.Error):
        return None
    try:
        import numpy as np
    except ImportError:
        return None
    samples = np.frombuffer(frames, dtype="<i2")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return (samples.astype("float32") / 32768.0)


def _load(name: str):
    from faster_whisper import WhisperModel
    with _LOCK:
        mdl = _MODEL_CACHE.get(name)
        if mdl is None:
            # 给目录而不是「模型名 + download_root」：1.2.1 里 download_root 是缓存目录
            # （transcribe.py 拿它当 cache_dir 查 models--Systran--… 那棵树），而下载落的是
            # 下面的扁平 <root>/<name>/。给目录时它走 os.path.isdir() 那条分支，
            # 既不查缓存也不碰网络，才是真离线。
            mdl = WhisperModel(str(model_root() / name), device="cpu", compute_type="int8")
            _MODEL_CACHE[name] = mdl
        return mdl


def _run_sync(data: bytes, filename: str, name: str) -> str:
    mdl = _load(name)
    audio = _pcm16_to_array(data)
    lang = str(db.get_setting("voiceLang", "zh") or "zh")
    kwargs = {"language": lang, "vad_filter": True, "beam_size": 1}
    if lang.lower().startswith("zh"):
        # 只在中文档下生效：换英文时拿中文样例当 prompt 会把输出往中文带
        kwargs["initial_prompt"] = ZH_SIMPLIFIED_PROMPT
    if audio is not None:
        segments, _info = mdl.transcribe(audio, **kwargs)
    else:
        # 浏览器解不出 PCM 时的退路：交给 faster-whisper 自带的解码器（要 PyAV）
        tmp = config.WORKSPACE / "tmp" / f"voice-{int(__import__('time').time() * 1000)}.bin"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        try:
            segments, _info = mdl.transcribe(str(tmp), **kwargs)
        finally:
            tmp.unlink(missing_ok=True)
    return "".join(seg.text for seg in segments).strip()


async def transcribe(audio: bytes, filename: str = "voice.wav") -> tuple[str, dict]:
    """就地转写。引擎或模型没就位时抛 AsrLocalError，由上层决定是否继续试远程。"""
    models = installed_models()
    if not models:
        raise AsrLocalError("还没下载本地语音模型：在麦克风旁点「下载本地模型」（约 75~145MB，一次即可）")
    if not _importable():
        raise AsrLocalError("本地语音引擎没装上（缺 faster-whisper）：点「安装本地引擎」重试，"
                            "或先用联网的自动档转写")
    name = wanted_model() if wanted_model() in models else models[0]
    try:
        text = await asyncio.to_thread(_run_sync, audio, filename, name)
    except Exception as e:  # noqa: BLE001
        raise AsrLocalError(f"本地 whisper 转写失败：{str(e)[:200]}") from e
    return text, {"model": name}


def _set_download(payload: dict) -> None:
    db.set_setting("whisperDownload", payload)


def download_model(name: str = "") -> dict:
    """后台线程下 ct2 模型；进度以 settings 落一份，界面轮询 /asr/local/status 看。"""
    name = (name or wanted_model() or DEFAULT_MODEL).strip().lower()
    if name not in MODELS:
        return {"ok": False, "message": f"只支持 {'/'.join(MODELS)} 这几档"}
    if name in installed_models():
        return {"ok": True, "mode": "already", "model": name}
    if not _importable():
        return {"ok": False, "message": "先装本地语音引擎（faster-whisper），再下模型"}
    running = db.get_setting("whisperDownload", {}) or {}
    if running.get("state") == "running":
        return {"ok": False, "message": "已经有一个下载在跑，等它结束"}

    def worker() -> None:
        os.environ.setdefault("HF_ENDPOINT", DEFAULT_HF_ENDPOINT)
        _set_download({"state": "running", "model": name, "startedAt": db.now(),
                       "endpoint": os.environ.get("HF_ENDPOINT", "")})
        try:
            from faster_whisper.utils import download_model as _dl
            # 这个参数叫 output_dir（download_root 是 WhisperModel 那边的名字）；
            # 给每档模型自己的目录，落出来的 <root>/<name>/model.bin 才合
            # installed_models() 的判据。
            dest = model_root() / name
            _dl(name, output_dir=str(dest), local_files_only=False)
            if not (dest / "model.bin").is_file():
                raise RuntimeError(f"下载流程走完了却没拿到 {dest / 'model.bin'}，"
                                   f"多半是镜像站没通")
            _set_download({"state": "done", "model": name, "finishedAt": db.now()})
        except Exception as e:  # noqa: BLE001
            _set_download({"state": "failed", "model": name, "finishedAt": db.now(),
                           "error": str(e)[:400]})

    threading.Thread(target=worker, daemon=True, name="whisper-download").start()
    return {"ok": True, "mode": "started", "model": name}


def install_engine() -> dict:
    """按需把 faster-whisper 装进 sidecar 自己那个 venv：先吃随包离线 wheels，再联网。"""
    running = db.get_setting("whisperEngineTask", {}) or {}
    if running.get("state") == "running":
        return {"ok": False, "message": "已经有一个安装在跑，等它结束"}
    py = Path(config.python_executable())
    if not py.exists():
        return {"ok": False, "message": "找不到本地 Python 解释器，请先完成首次引导"}

    def worker() -> None:
        db.set_setting("whisperEngineTask", {"state": "running", "startedAt": db.now()})
        env = {**os.environ, "DRAGON_USER_DATA": str(config.USER_DATA),
               "DRAGON_BOOTSTRAP_STAGE": "asr", "PYTHONUTF8": "1"}
        import subprocess
        try:
            # 3600s：装包这条路现在是「离线 wheels -> 默认源 -> 四个镜像」，
            # 每个镜像自己就允许跑到 420s，1800 会把还在换源的那次误判成安装失败
            p = subprocess.run([str(py), str(config.PROJECT_ROOT / "runtime" / "bootstrap.py")],
                               capture_output=True, text=True, timeout=3600, env=env,
                               encoding="utf-8", errors="replace")
            out = (p.stdout + "\n" + p.stderr)[-1200:]
            ok = p.returncode == 0 and _importable()
            db.set_setting("whisperEngineTask", {
                "state": "done" if ok else "failed", "finishedAt": db.now(),
                "output": out})
        except Exception as e:  # noqa: BLE001
            db.set_setting("whisperEngineTask", {"state": "failed", "finishedAt": db.now(),
                                                 "output": str(e)[:1200]})

    threading.Thread(target=worker, daemon=True, name="asr-engine-install").start()
    return {"ok": True, "mode": "started"}
