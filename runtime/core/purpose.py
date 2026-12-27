# -*- coding: utf-8 -*-
"""工具「用途说明」：与云端 service/service_harness/agent/tools/purpose.py 同源。"""
from __future__ import annotations

import copy
import json
from typing import Any, AsyncGenerator, Callable, Optional

from agentscope.tool import ToolBase, ToolMiddlewareBase

PURPOSE_KEY = "purpose"
PURPOSE_DESCRIPTION = (
    "一句话说明这次调用要做什么、结果用来干什么（这句话会直接展示给用户看）。"
    "中文、不超过 40 字、动词开头；写目的而不是复述参数。"
)
_PURPOSE_ALIAS: dict[str, str] = {"Bash": "description", "PowerShell": "description"}
_PURPOSE_REPLACES: dict[str, tuple[str, ...]] = {
    "Bash": ("description",),
    "PowerShell": ("description",),
}
PURPOSE_MAX_CHARS = 200


class PurposeStripper(ToolMiddlewareBase):
    async def on_tool_call(
        self,
        tool: ToolBase,
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[Any, None]],
    ) -> AsyncGenerator[Any, None]:
        kwargs = {k: v for k, v in (input_kwargs or {}).items() if k != PURPOSE_KEY}
        async for chunk in next_handler(**kwargs):
            yield chunk


def purpose_middlewares() -> list[ToolMiddlewareBase]:
    return [PurposeStripper()]


def with_purpose_schema(tool: ToolBase) -> ToolBase:
    schema = copy.deepcopy(getattr(tool, "input_schema", None) or {})
    if not isinstance(schema, dict):
        return tool
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        properties = {}
        schema["properties"] = properties
    for stale in _PURPOSE_REPLACES.get(str(getattr(tool, "name", "")), ()):
        properties.pop(stale, None)
    properties.setdefault(PURPOSE_KEY, {"type": "string", "description": PURPOSE_DESCRIPTION})
    tool.input_schema = schema
    return tool


def extract_purpose(tool_name: str, arguments: Optional[str]) -> Optional[str]:
    if not arguments:
        return None
    try:
        parsed = json.loads(arguments)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    keys = [PURPOSE_KEY]
    alias = _PURPOSE_ALIAS.get(str(tool_name))
    if alias:
        keys.append(alias)
    for key in keys:
        text = str(parsed.get(key) or "").strip()
        if text:
            return text[:PURPOSE_MAX_CHARS]
    return None
