# -*- coding: utf-8 -*-
"""语音转写（ASR）：录到的音先靠「已有 key 自动档」转，转不动再落本地 whisper。

一、为什么不走 Web Speech API
Electron 33（Chromium 130）里 ``window.webkitSpeechRecognition`` 对象是在的，
``start()`` 也会回 ``onstart``，但内核不带 Google 语音后端，紧接着就是
``onerror('network')`` —— 打包件 CDP 实测事件序列 ``start → error=network → end``，
界面表现成「点了麦克风没反应」。``navigator.mediaDevices.getUserMedia`` 反倒是真能
取到麦克风轨道，所以录音留在渲染层，转写这一步交给模型。

二、为什么不让用户必须先配一条 ASR 模型（对齐 WorkBuddy / Kimi / 腾讯 ima 的观感）
那几家「不用配就能语音」的共同点不是「把音频丢给聊天 LLM」，而是**另有一条 ASR 通道**，
只是密钥由厂商或管理员持有。桌面端用户自带 key，于是等价做法是：
**同一个厂商的同一把 key 换个模型名就能转写** —— 通义 key 能调 qwen3-asr-flash、
OpenAI key 能调 whisper-1、智谱 key 能调 glm-asr。所以自动档借用对话模型那条记录的
密钥，模型名与端点按厂商映射表给，用户一个字段都不用填。
（反例：Moonshot 公开 API 至今不收音频，deepseek 也没有 ASR 型号 —— 这类 provider
直接不进自动档，落本地 whisper。）
注意百炼的 qwen3-asr-flash **只**有 OpenAI 兼容的 /chat/completions（音频作为 input_audio 的
base64 data URI），没有 /audio/transcriptions 那个口，所以映射表里还要标出该试哪种形态；
而它的文档地址就是 ``https://{业务空间ID}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1``
（用户填的往往正是这一串），所以自动档会**先试该行自己的 base_url，再补厂商公共网关**，
两者都只借 key、换型号名；自建网关另当别论（在「模型配置」勾上那条就原样使用）。

三、本地兜底（core/asr_local.py）
远程不通 / 没网 / 不想把语音送出机器时，用随包 faster-whisper（cpu + int8）就地转写。
引擎与模型都不在核心安装清单里，缺了就明确回话并给一键安装/下载入口，不做静默降级。

四、失败口径
每种形态各留一句原因（最多 3 条），最后拼成人话回给界面；只回最后一条会把
「API Key 不对」掩成「这个网关没有 chat 口」。
"""
from __future__ import annotations

import base64
import time
from typing import Any, Optional

import httpx

from . import db

MAX_AUDIO_BYTES = 25 * 1024 * 1024
# 连接 5s 就够：连不上是常态里的常态，不该让界面转半分钟圈
TIMEOUT = httpx.Timeout(45.0, connect=5.0)
MAX_REMOTE_PLANS = 8

# 请求形态：OpenAI 系的转写口 vs 多模态 chat 口（百炼 Qwen-ASR 只有后者）
FORM_TRANSCRIPTIONS = "transcriptions"
FORM_CHAT = "chat"
BOTH_FORMS = (FORM_TRANSCRIPTIONS, FORM_CHAT)

# provider → 公共 ASR 网关 + 可试的型号名（key 沿用对话模型那条记录）
# 只列确实有 ASR 型号的厂商：Moonshot 公开 API 至今不收音频，留着只会让用户白等
# 一次注定失败的请求（它要语音就落本地 whisper）
# forms：这家厂商该试哪种请求形态。百炼的 Qwen-ASR 只有 chat/completions（官方文档
# 明确写了没有 transcriptions 端点），sensevoice/paraformer 要公网音频 URL，本机录音用不上
# 型号顺序按真 key 探针（_patch/b15/real_probe.py）的结果排：qwen3-asr-flash 在用户的
# 业务空间网关与公共网关上都 HTTP 200（吃纯音回 content:""），qwen-audio-asr 回 404
# model_not_found —— 留着它只为兜住个别只开了老型号的空间，正常路径轮不到它
AUTO_PROVIDERS: dict[str, dict] = {
    "dashscope": {"base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                  "models": ["qwen3-asr-flash", "qwen-audio-asr"],
                  "forms": [FORM_CHAT]},
    "zhipu": {"base": "https://open.bigmodel.cn/api/paas/v4", "models": ["glm-asr"]},
    "openai": {"base": "https://api.openai.com/v1",
               "models": ["whisper-1", "gpt-4o-mini-transcribe"]},
}

_FORMAT_BY_SUFFIX = (
    (".wav", "wav"), (".mp3", "mp3"), (".flac", "flac"), (".ogg", "ogg"),
    (".oga", "ogg"), (".webm", "webm"), (".m4a", "m4a"), (".aac", "aac"),
    (".opus", "opus"), (".amr", "amr"),
)

ENGINE_AUTO = "auto"      # 远程优先，失败落本地
ENGINE_REMOTE = "remote"  # 只走远程
ENGINE_LOCAL = "local"    # 只走本地（离线优先）


class AsrError(Exception):
    """转写彻底失败：message 会原样顶到界面上，必须是人话 + 下一步动作。"""


class _Unsupported(Exception):
    """这一形态不适用（没这个口 / 模型不认 / 回执不是转写形状）：换下一条路。

    注意不要把「200 + 空文本」塞进来：那是模型听完了没听到声音，属于跑通。
    """


class _Unreachable(Exception):
    """网络层连不上：后面的远程计划大概率同样连不上，直接收手去试本地。"""


def audio_format(filename: str) -> str:
    low = (filename or "").lower()
    for suffix, fmt in _FORMAT_BY_SUFFIX:
        if low.endswith(suffix):
            return fmt
    return "wav"


def _rows_ordered(model_id: Optional[int]) -> list[dict]:
    """候选模型记录：显式指定 > 界面选的语音模型 > 当前对话用的那条 > 其余启用的。"""
    rows: list[dict] = []
    seen: set[int] = set()

    def add(row: Optional[dict]) -> None:
        if row and row.get("id") not in seen:
            seen.add(row["id"])
            rows.append(row)

    if model_id:
        add(db.query_one("SELECT * FROM local_models WHERE id=?", (int(model_id),)))
    if db.get_setting("asrModelId"):
        add(db.query_one("SELECT * FROM local_models WHERE id=?",
                         (int(db.get_setting("asrModelId")),)))
    active = db.get_setting("activeModelIdLocal") or db.get_setting("activeModelId")
    if active:
        add(db.query_one("SELECT * FROM local_models WHERE id=?", (int(active),)))
    for r in db.query("SELECT * FROM local_models WHERE status=1 ORDER BY id DESC"):
        add(r)
    if model_id and not rows:
        raise AsrError(f"指定的模型 #{model_id} 不存在：请到「模型配置」里确认它还在")
    return rows


def remote_plans(model_id: Optional[int] = None) -> list[dict]:
    """拼出要试的 (端点, 型号, key) 清单。

    勾了 supports_audio 的记录原样生效（自建网关、私有化部署靠这一档）；没勾的
    只提供 key，端点与型号按厂商映射表给 —— 这就是「不用配也能语音」那一段。
    自动档会先试该行自己填的 base_url（百炼的业务空间网关本身就是 ASR 文档地址），
    再补厂商公共网关；只换型号名，不动密钥。
    """
    plans: list[dict] = []
    picked: set[tuple] = set()

    def add(base: str, model: str, key: str, row: dict, source: str,
            forms: Optional[list] = None) -> None:
        base = (base or "").strip().rstrip("/")
        if not base or not model:
            return
        sig = (base, model)
        if sig in picked:
            return
        picked.add(sig)
        plans.append({"base": base, "model": model, "apiKey": key, "source": source,
                      "rowId": row.get("id"), "label": row.get("name") or model,
                      "forms": list(forms or BOTH_FORMS)})

    for row in _rows_ordered(model_id):
        key = str(row.get("api_key") or "")
        provider = str(row.get("provider") or "").strip().lower()
        own = str(row.get("base_url") or "").strip()
        if not key and provider != "ollama":
            continue
        if row.get("supports_audio"):
            # 用户勾了：他说这就是个转写端点，两种形态都值得按他填的地址试一次
            add(own or AUTO_PROVIDERS.get(provider, {}).get("base", ""),
                str(row.get("model_name") or ""), key, row, "marked")
        spec = AUTO_PROVIDERS.get(provider)
        if spec:
            bases = [b for b in (own, spec["base"]) if b]
            for name in spec["models"]:
                for b in bases:
                    add(b, name, key, row, "borrowed", spec.get("forms"))
    return plans[:MAX_REMOTE_PLANS]


def _headers(plan: dict) -> dict:
    head = {"Accept": "application/json"}
    if plan.get("apiKey"):
        head["Authorization"] = f"Bearer {plan['apiKey']}"
    return head


async def _via_transcriptions(plan: dict, audio: bytes, filename: str) -> str:
    """形态 1：OpenAI 兼容 /audio/transcriptions（whisper-1、glm-asr、ollama）。"""
    url = plan["base"] + "/audio/transcriptions"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.post(
                url, headers=_headers(plan), data={"model": plan["model"]},
                files={"file": (filename, audio, f"audio/{audio_format(filename)}")})
    except httpx.HTTPError as e:
        raise _Unreachable(f"请求 {url} 失败：{type(e).__name__}") from e
    if resp.status_code in (404, 405):
        raise _Unsupported(f"{url} 不存在（HTTP {resp.status_code}）")
    if resp.status_code == 401:
        raise _Unsupported(f"{plan['label']} 的密钥没通过（HTTP 401）")
    if resp.status_code >= 400:
        # 带上地址：走代理时被回 502 而响应体为空，只说「HTTP 502」用户无从判断是哪一头
        raise _Unsupported(f"{url} HTTP {resp.status_code}：{resp.text[:160] or '（空响应体）'}")
    try:
        body = resp.json()
    except ValueError:
        raise _Unsupported(f"{url} 返回的不是 JSON") from None
    if not isinstance(body, dict):
        raise _Unsupported(f"{url} 的回执不是对象：{str(body)[:120]}")
    # 空串是合法结果：静音、纯噪音就是这样。只有回执里连 text 类字段都没有，
    # 才说明这个地址不是转写口（该换形态）。拿「没听到声音」当「这条路坏了」，
    # 会把后面的计划全烧一遍，再骗用户去装本地模型。
    for key in ("text", "transcript", "result"):
        if key in body:
            return str(body.get(key) or "").strip()
    raise _Unsupported(f"{url} 的回执没有 text 字段：{str(body)[:160]}")


def _audio_contents(filename: str, audio: bytes) -> list[list[dict]]:
    """形态 2 的两种 content 写法：qwen3-asr 认 input_audio，qwen-audio-asr 认 audio。"""
    b64 = base64.b64encode(audio).decode("ascii")
    fmt = audio_format(filename)
    return [
        [{"type": "input_audio", "input_audio": {"data": f"data:;base64,{b64}", "format": fmt}}],
        [{"type": "audio", "audio": f"data:audio/{fmt};base64,{b64}"}],
    ]


def _chat_text(body: Any) -> str:
    """chat 回执里的正文：可能是 str，也可能是 [{"text": ...}] 分段。"""
    if not isinstance(body, dict):
        return ""
    choices = body.get("choices") or []
    if not choices:
        return str(body.get("text") or "").strip()
    content = ((choices[0] or {}).get("message") or {}).get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for piece in content:
            if isinstance(piece, dict):
                parts.append(str(piece.get("text") or piece.get("content") or ""))
            elif isinstance(piece, str):
                parts.append(piece)
        return "".join(parts).strip()
    if isinstance(content, dict):
        return str(content.get("text") or "").strip()
    return ""


def _chat_completed(body: Any) -> bool:
    """模型是不是真跑完了：有 choices 或顶层 text。content 为空串也算跑完（静音就是这样）。"""
    if not isinstance(body, dict):
        return False
    if "choices" in body or "text" in body:
        return True
    return isinstance(body.get("message") or body.get("output"), (str, list, dict))


async def _via_chat(plan: dict, audio: bytes, filename: str) -> str:
    """形态 2：多模态 chat/completions 直接吃 base64 音频（没有转写口的网关走这条）。"""
    url = plan["base"] + "/chat/completions"
    head = {**_headers(plan), "Content-Type": "application/json"}
    last = "没有可用形态"
    for content in _audio_contents(filename, audio):
        payload = {"model": plan["model"], "stream": False,
                   "messages": [{"role": "user", "content": content}]}
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                resp = await client.post(url, headers=head, json=payload)
        except httpx.HTTPError as e:
            raise _Unreachable(f"请求 {url} 失败：{type(e).__name__}") from e
        if resp.status_code >= 400:
            last = f"{url} HTTP {resp.status_code}：{resp.text[:160] or '（空响应体）'}"
            continue
        try:
            body = resp.json()
        except ValueError:
            last = f"{url} 返回的不是 JSON"
            continue
        if _chat_completed(body):
            return _chat_text(body)
        last = f"{url} 的回执不像转写结果：{str(body)[:160]}"
    raise _Unsupported(last)


async def _try_remote(audio: bytes, filename: str, model_id: Optional[int],
                      notes: list[str]) -> tuple[str, dict]:
    """逐个远程计划试；返回 (文本, 命中的计划)。网络不通时抛 _Unreachable。

    第一条跑通的计划就收尾，哪怕回转写是空的：空是「没听到声音」，
    该由界面说「没听清」，不该继续烧后面的网关，更不该把用户推去装本地模型。
    """
    plans = remote_plans(model_id)
    if not plans:
        notes.append("[远程] 没有可借用的密钥：请到「模型配置」填好 API Key")
        return "", {}
    for plan in plans:
        runners = {FORM_TRANSCRIPTIONS: _via_transcriptions, FORM_CHAT: _via_chat}
        for form_key in plan.get("forms") or list(BOTH_FORMS):
            runner = runners.get(form_key)
            if runner is None:
                continue
            form = ("audio/transcriptions" if form_key == FORM_TRANSCRIPTIONS
                    else "chat/completions")
            try:
                text = await runner(plan, audio, filename)
            except _Unsupported as e:
                notes.append(f"[{plan['model']}·{form}] {e}")
                continue
            return text, {**plan, "form": form}
    return "", {}


async def transcribe(audio: bytes, filename: str = "voice.wav",
                     model_id: Optional[int] = None) -> dict:
    """录音字节 → 文本。失败一律以 AsrError 抛出，message 可直接进 toast。"""
    if not audio:
        raise AsrError("录音是空的：点一下麦克风，说完再点一下结束")
    if len(audio) > MAX_AUDIO_BYTES:
        raise AsrError(f"录音太大（{len(audio) // 1024 // 1024}MB，上限 "
                       f"{MAX_AUDIO_BYTES // 1024 // 1024}MB）：说短一点再试")
    engine = str(db.get_setting("voiceEngine", ENGINE_AUTO) or ENGINE_AUTO)
    t0 = time.time()
    notes: list[str] = []

    # 强制档位就只走那一档（报得清楚胜过默默改口），auto 才是远程优先、失败落本地
    if engine == ENGINE_LOCAL:
        order = [ENGINE_LOCAL]
    elif engine == ENGINE_REMOTE:
        order = [ENGINE_REMOTE]
    else:
        order = [ENGINE_REMOTE, ENGINE_LOCAL]
    for stage in order:
        if stage == ENGINE_REMOTE:
            try:
                text, plan = await _try_remote(audio, filename, model_id, notes)
            except _Unreachable as e:
                notes.append(f"[远程] {e}")
                plan = {}
                text = ""
            if plan:   # 跑通了这一条，文本为空也照发（界面按「没听清」处理）
                return {"text": text, "engine": "remote", "ms": int((time.time() - t0) * 1000),
                        "model": plan.get("model"), "modelName": plan.get("label"),
                        "form": plan.get("form"), "source": plan.get("source"),
                        "heard": bool(text)}
        else:
            from . import asr_local
            try:
                text, info = await asr_local.transcribe(audio, filename)
            except asr_local.AsrLocalError as e:
                notes.append(f"[本地 whisper] {e}")
                continue
            return {"text": text, "engine": "local", "ms": int((time.time() - t0) * 1000),
                    "model": info.get("model"),
                    "modelName": f"本地 whisper/{info.get('model')}", "heard": bool(text)}

    tips = "；".join(notes[:3])
    if len(notes) > 3:
        tips += f"；（另有 {len(notes) - 3} 条原因）"
    raise AsrError(f"语音转写失败：{tips}\n"
                   "两条出路：在「模型配置 → 语音输入」看它到底借到了哪把 key，"
                   "或点「安装本地引擎 + 下载本地模型」用离线 whisper（不依赖厂商网关）")


def asr_status() -> dict:
    """界面用的一份现状：会走哪条路、本地引擎/模型缺哪一块。"""
    from . import asr_local
    try:
        plans = remote_plans(None)
    except AsrError:
        plans = []
    return {
        "engine": str(db.get_setting("voiceEngine", ENGINE_AUTO) or ENGINE_AUTO),
        "asrModelId": db.get_setting("asrModelId"),
        "marked": models_marked(),
        "remote": [{"label": p["label"], "model": p["model"], "source": p["source"],
                    "forms": p["forms"]} for p in plans],
        "local": asr_local.status(),
    }


def models_marked() -> list[dict]:
    """用户勾了「支持语音转写」的模型（不含密钥，可直接回给渲染层）。"""
    rows = db.query("SELECT id,name,provider,model_name,base_url FROM local_models"
                    " WHERE status=1 AND supports_audio=1 ORDER BY id DESC")
    return [{**r, "apiKeyMasked": ""} for r in rows]
