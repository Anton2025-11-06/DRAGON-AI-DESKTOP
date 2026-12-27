# -*- coding: utf-8 -*-
"""桌面端本地模型配置 → agentscope ChatModel（复用云端 model_factory 口径）。"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import SecretStr

from agentscope.credential import DashScopeCredential, OpenAICredential
from agentscope.model import DashScopeChatModel, OpenAIChatModel

from . import db

PROVIDERS = ("openai", "dashscope", "zhipu", "deepseek", "moonshot", "ollama", "custom")
_OPENAI_COMPATIBLE = ("openai", "zhipu", "deepseek", "moonshot", "ollama", "custom")


def _mask(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return key[:4] + "****" + key[-4:]


def _model_view(r: dict) -> dict:
    """模型行 → 前端形状：camelCase 字段 + 密钥明文（apiKey）。

    编辑表单靠 modelName / baseUrl / apiKey 回填；此前直接返回库列名 model_name /
    base_url 且只下发脱敏掩码，点「编辑」后配置全是空的、密钥也看不到。密钥存在本机
    SQLite，列表与编辑表单都按明文回显（云端授权模型凭据不经过这里）；apiKeyMasked
    保留给旧调用方兼容。
    """
    key = r.get("api_key") or ""
    return {
        "id": r.get("id"),
        "name": r.get("name") or "",
        "provider": r.get("provider") or "",
        "modelName": r.get("model_name") or "",
        "baseUrl": r.get("base_url") or "",
        "apiKey": key,
        "apiKeyMasked": _mask(key),
        "supportsFunctionCall": bool(r.get("supports_function_call")),
        "supportsAudio": bool(r.get("supports_audio")),
        "status": bool(r.get("status")),
        "created_at": r.get("created_at"),
        "updated_at": r.get("updated_at"),
    }


def list_models(enabled_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM local_models"
    if enabled_only:
        sql += " WHERE status=1 AND supports_function_call=1"
    rows = db.query(sql + " ORDER BY id DESC")
    return [_model_view(r) for r in rows]


def get_model(model_id: int) -> Optional[dict]:
    row = db.query_one("SELECT * FROM local_models WHERE id=?", (model_id,))
    if not row:
        return None
    row["status"] = bool(row["status"])
    row["supportsFunctionCall"] = bool(row["supports_function_call"])
    row["supportsAudio"] = bool(row.get("supports_audio"))
    return row


def save_model(payload: dict) -> dict:
    mid = payload.get("id")
    name = str(payload.get("name") or "").strip()
    provider = str(payload.get("provider") or "openai").strip().lower()
    model_name = str(payload.get("modelName") or "").strip()
    base_url = str(payload.get("baseUrl") or "").strip()
    api_key = str(payload.get("apiKey") or "").strip()
    supports = 1 if payload.get("supportsFunctionCall", True) else 0
    # 默认不勾：绝大多数自配模型是对话模型，勾了才按它自己的地址调转写
    audio = 1 if payload.get("supportsAudio") else 0
    status = 1 if payload.get("status", True) else 0
    if not name or not model_name:
        raise ValueError("模型名称与 modelName 不能为空")
    ts = db.now()
    if mid:
        existing = get_model(int(mid))
        if not existing:
            raise ValueError("模型不存在")
        if not api_key:
            api_key = existing["api_key"]
        db.execute("UPDATE local_models SET name=?,provider=?,model_name=?,base_url=?,"
                   "api_key=?,supports_function_call=?,supports_audio=?,status=?,"
                   "updated_at=? WHERE id=?",
                   (name, provider, model_name, base_url, api_key, supports, audio,
                    status, ts, mid))
        return _model_view(get_model(int(mid)))
    new_id = db.execute("INSERT INTO local_models(name,provider,model_name,base_url,api_key,"
                        "supports_function_call,supports_audio,status,created_at,updated_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (name, provider, model_name, base_url, api_key,
                         supports, audio, status, ts, ts))
    return _model_view(get_model(new_id))


def delete_model(model_id: int) -> bool:
    db.execute("DELETE FROM local_models WHERE id=?", (model_id,))
    return True


def build_model(model_id: int) -> tuple[Any, str]:
    cfg = get_model(int(model_id or 0))
    if not cfg or not cfg["status"]:
        raise ValueError("本地模式还没有可用的模型：请在「模型配置」中添加并启用一个支持工具调用的模型、填好 API Key，"
                         "或切到「云端模式」直接使用云端 AI 中台已授权模型")
    if not cfg["supports_function_call"]:
        raise ValueError("该模型未开启工具调用能力，无法驱动智能体：请在「模型配置」中开启")
    if not cfg["api_key"] and cfg["provider"] not in ("ollama",):
        raise ValueError(f"模型「{cfg['name']}」未配置 API Key：请在「模型配置」中补全密钥，或切到「云端模式」")
    provider = cfg["provider"]
    mn = cfg["model_name"]
    if provider == "dashscope":
        return DashScopeChatModel(
            credential=DashScopeCredential(api_key=SecretStr(cfg["api_key"])),
            model=mn,
        ), mn
    if provider in _OPENAI_COMPATIBLE:
        base_url = cfg["base_url"]
        if not base_url and provider != "ollama":
            raise ValueError(f"{provider} 通道需要配置 base_url")
        return OpenAIChatModel(
            credential=OpenAICredential(api_key=SecretStr(cfg["api_key"] or "EMPTY"),
                                        base_url=base_url or "http://127.0.0.1:11434/v1"),
            model=mn,
        ), mn
    raise ValueError(f"不支持的供应商: {provider}")


def default_model_id() -> Optional[int]:
    row = db.query_one("SELECT id FROM local_models WHERE status=1 AND "
                       "supports_function_call=1 ORDER BY id DESC LIMIT 1")
    return row["id"] if row else None
