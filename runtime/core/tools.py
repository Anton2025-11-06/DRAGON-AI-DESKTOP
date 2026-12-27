# -*- coding: utf-8 -*-
"""桌面端 harness 平台能力工具：产物登记 / 链接交付 / 云端知识库检索 / MCP 工具桥。"""
from __future__ import annotations

import posixpath
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from agentscope.message import TextBlock
from agentscope.permission import (
    PermissionBehavior, PermissionContext, PermissionDecision,
)
from agentscope.tool import ToolBase, ToolChunk

from . import config
from .purpose import PURPOSE_DESCRIPTION

MAX_OUTPUT_FILES = 20
MAX_OUTPUT_LINKS = 5


def _normalize_artifacts(files: Any) -> list[dict]:
    root = Path(config.WORKSPACE).resolve()
    out: list[dict] = []
    seen: set[str] = set()
    for f in files or []:
        if not isinstance(f, dict):
            continue
        raw = str(f.get("path") or "").strip()
        if not raw:
            continue
        p = Path(raw)
        if not p.is_absolute():
            p = root / p
        try:
            rp = p.resolve()
            rp.relative_to(root)
        except (ValueError, OSError):
            continue
        key = str(rp)
        if key in seen:
            continue
        seen.add(key)
        name = str(f.get("name") or "").strip() or rp.name
        if not posixpath.splitext(name)[1]:
            name += rp.suffix
        out.append({"name": name, "path": key,
                    "description": str(f.get("description") or "").strip()})
        if len(out) >= MAX_OUTPUT_FILES:
            break
    return out


def _normalize_links(links: Any) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for item in links or []:
        if not isinstance(item, dict):
            continue
        raw = "".join(c for c in str(item.get("url") or "") if c > " " and c != "\x7f")
        if not raw or "://" not in raw:
            continue
        if urlparse(raw).scheme not in ("http", "https"):
            continue
        if raw in seen:
            continue
        seen.add(raw)
        out.append({"name": str(item.get("name") or "").strip() or urlparse(raw).netloc,
                    "url": raw,
                    "description": str(item.get("description") or "").strip()})
        if len(out) >= MAX_OUTPUT_LINKS:
            break
    return out


_PRESENT_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "files": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "本地工作区内文件的绝对路径"},
                "name": {"type": "string"},
                "description": {"type": "string"},
            }, "required": ["path"]}},
        "purpose": {"type": "string", "description": PURPOSE_DESCRIPTION},
    },
    "required": ["files"],
}


class PresentOutput(ToolBase):
    name = "present_output"
    description = ("在你即将结束本轮、且产出了给用户交付的文件时调用，把这些文件的"
                   "工作区绝对路径登记进来，前端会渲染成文件卡片并预览。只登记最终产物。")
    input_schema = _PRESENT_OUTPUT_SCHEMA
    is_read_only = True
    is_concurrency_safe = True
    is_state_injected = False
    is_external_tool = False

    async def check_permissions(self, tool_input, context):
        return PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                  message="仅登记文件路径，无副作用")

    async def call(self, files: list | None = None, purpose: str = ""):
        _ = purpose
        cleaned = _normalize_artifacts(files)
        if not cleaned:
            return ToolChunk(content=[TextBlock(text="没有有效的工作区文件路径，本次未登记。")])
        return ToolChunk(
            content=[TextBlock(text="已登记交付文件：" + "、".join(a["name"] for a in cleaned))],
            metadata={"artifacts": cleaned},
        )


_PRESENT_LINK_SCHEMA = {
    "type": "object",
    "properties": {
        "links": {"type": "array", "items": {
            "type": "object",
            "properties": {"url": {"type": "string"}, "name": {"type": "string"},
                           "description": {"type": "string"}},
            "required": ["url"]}},
        "purpose": {"type": "string", "description": PURPOSE_DESCRIPTION},
    },
    "required": ["links"],
}


class PresentLink(ToolBase):
    name = "present_link"
    description = ("需要用户去外部页面亲手完成一件事（授权/扫码/填设备码）时调用，"
                   "把 http/https 链接交给前端渲染成可点卡片。")
    input_schema = _PRESENT_LINK_SCHEMA
    is_read_only = True
    is_concurrency_safe = True
    is_state_injected = False
    is_external_tool = False

    async def check_permissions(self, tool_input, context):
        return PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                  message="仅交付链接展示，无副作用")

    async def call(self, links: list | None = None, purpose: str = ""):
        _ = purpose
        cleaned = _normalize_links(links)
        if not cleaned:
            return ToolChunk(content=[TextBlock(text="没有有效的 http/https 链接。")])
        return ToolChunk(
            content=[TextBlock(text="已交付链接：" + "、".join(a["name"] for a in cleaned))],
            metadata={"links": cleaned},
        )


class KBSearchTool(ToolBase):
    """调用云端知识库检索接口（桌面端知识库统一使用云端）。"""

    name = "kb_search"
    description = ("检索云端知识库。按用户本轮挂载的知识库限定范围；"
                   "回答时如实标注命中的文档与出处，不要编造。")
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "检索问题或关键词"},
            "kb_ids": {"type": "array", "items": {"type": "integer"},
                       "description": "限定检索的知识库 id；空=本轮挂载的全部库"},
            "top_k": {"type": "integer", "description": "返回条数，默认 8"},
            "purpose": {"type": "string", "description": PURPOSE_DESCRIPTION},
        },
        "required": ["query"],
    }
    is_read_only = True
    is_concurrency_safe = True
    is_state_injected = False
    is_external_tool = False

    def __init__(self, cloud: Any, allowed_kb_ids: list[int]):
        self.cloud = cloud
        self.allowed_kb_ids = [int(x) for x in (allowed_kb_ids or [])]

    async def check_permissions(self, tool_input, context):
        return PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                  message="知识库检索只读")

    async def call(self, query: str, kb_ids: Optional[list] = None,
                   top_k: int = 8, purpose: str = ""):
        _ = purpose
        ids = [int(x) for x in (kb_ids or [])] or self.allowed_kb_ids
        if self.allowed_kb_ids:
            ids = [i for i in ids if i in self.allowed_kb_ids]
        try:
            data = await self.cloud.retrieve(query=query, kb_ids=ids, top_k=top_k)
        except Exception as e:  # noqa: BLE001
            return ToolChunk(content=[TextBlock(text=f"知识库检索失败：{e}")],
                             metadata={"state": "error"})
        rows = data.get("rows") or data.get("hits") or []
        if not rows and isinstance(data.get("data"), dict):
            rows = data["data"].get("rows") or data["data"].get("hits") or []
        if not rows:
            return ToolChunk(content=[TextBlock(text="知识库没有检索到相关内容。")],
                             metadata={"state": "success", "sources": []})
        lines = []
        sources = []
        for i, r in enumerate(rows[:top_k], 1):
            title = r.get("title") or r.get("doc_name") or r.get("document_name") or ""
            content = r.get("content") or r.get("text") or ""
            kb = r.get("kb_name") or r.get("kb_id") or ""
            lines.append(f"[{i}] 库={kb} 文档={title}\n{content[:1200]}")
            sources.append({"kb": kb, "doc": title,
                            "score": r.get("score"), "chunk_id": r.get("chunk_id")})
        return ToolChunk(
            content=[TextBlock(text="\n\n".join(lines))],
            metadata={"state": "success", "sources": sources},
        )


class RemoteMCPTool(ToolBase):
    """把云端/本地 MCP 连接器暴露的工具桥成 agentscope ToolBase。"""

    is_read_only = False
    is_concurrency_safe = True
    is_state_injected = False
    is_external_tool = False

    def __init__(self, name: str, description: str, schema: dict, invoke,
                 strip_purpose: bool = True):
        self.name = name
        self.description = description or name
        self.input_schema = schema or {"type": "object", "properties": {}}
        self._invoke = invoke
        # 远端工具自己声明了 purpose 参数时不能剥，否则入参对不上（与云端 mcp_tools 同口径）
        self._strip_purpose = strip_purpose

    async def check_permissions(self, tool_input, context):
        return PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                  message="MCP 连接器工具")

    async def call(self, **kwargs):
        if self._strip_purpose:
            kwargs.pop("purpose", None)
        try:
            result = await self._invoke(self.name, kwargs)
            return ToolChunk(content=[TextBlock(text=str(result))],
                             metadata={"state": "success"})
        except Exception as e:  # noqa: BLE001
            return ToolChunk(content=[TextBlock(text=f"MCP 工具调用失败：{e}")],
                             metadata={"state": "error"})
