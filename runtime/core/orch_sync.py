# -*- coding: utf-8 -*-
"""编排配置与云端对齐：摘要行判定、detail 归一化与回写。

云端 page 列表行是精简摘要（single 不带 systemPrompt，team/goal/sop 不带
leader/members/steps 正文）。历史版本曾把摘要行直接落库成 config_json，导致
桌面端执行团队/目标/SOP 时缺成员报错「团队模式至少需要一个成员」。这里把
摘要判定、详情归一化与回写集中成一份，catalog 的列表接口与 runner 的执行前
兜底共用。
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from . import db
from .cloud_client import CloudClient

log = logging.getLogger("dragon.desktop.orch_sync")


def is_summary_only(mode: str, cfg: Any) -> bool:
    """config 是否只是云端 page 摘要（缺关键执行字段，无法直接实例化）。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    if mode == "team":
        return not cfg.get("members")
    if mode == "goal":
        return "executor" not in cfg and "verifier" not in cfg
    if mode == "sop":
        return not cfg.get("steps")
    if mode == "single":
        # detail 归一化后的 single 一定带 systemPrompt 键（哪怕空串）；摘要行没有
        return "systemPrompt" not in cfg and "system_prompt" not in cfg
    return False


def normalize_detail(mode: str, detail: dict) -> dict:
    """把云端 detail 归一成桌面端编辑器吃的 config 形状。"""
    detail = detail or {}
    name = detail.get("name") or ""
    purpose = detail.get("purpose") or ""
    status = bool(detail.get("status", 1))
    if mode == "single":
        # 单智能体 detail 是扁平的：systemPrompt / mounts 直接挂在顶层
        return {"name": name, "purpose": purpose, "status": status,
                "systemPrompt": detail.get("systemPrompt") or "",
                "mounts": detail.get("mounts") or {}}
    # 团队/目标/SOP：detail.config 已是 {leader,members}/{executor,verifier}/{steps}
    cfg = dict(detail.get("config") or {})
    cfg["name"], cfg["purpose"], cfg["status"] = name, purpose, status
    return cfg


async def fetch_detail(mode: str, cloud_id: int) -> Optional[dict]:
    """按云端 id 取 detail；失败返回 None（网络/鉴权问题不向上抛）。"""
    try:
        return await CloudClient().orch_detail(mode, int(cloud_id))
    except Exception as e:  # noqa: BLE001
        log.warning("orch detail %s#%s fetch failed: %s", mode, cloud_id, e)
        return None


def save_detail(row: dict, mode: str, detail: dict, sync_state: str = "cloud") -> dict:
    """把 detail 归一化后回写 orch_configs，返回写入的 config。"""
    config = normalize_detail(mode, detail)
    status = int(bool(config.get("status", True)))
    name = detail.get("name") or row.get("name") or ""
    purpose = config.get("purpose") or row.get("purpose") or ""
    db.execute("UPDATE orch_configs SET name=?,purpose=?,config_json=?,status=?,"
               "sync_state=?,updated_at=? WHERE id=?",
               (name, purpose, db.jdump(config), status, sync_state,
                db.now(), row["id"]))
    return config
