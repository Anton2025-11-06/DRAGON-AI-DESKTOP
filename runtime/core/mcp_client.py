# -*- coding: utf-8 -*-
"""桌面端 MCP 协议客户端（官方 mcp SDK：initialize + session + tools/list + tools/call）。

桌面端直连 MCP 必须走完整协议握手：Streamable HTTP 服务端（如云端 RAG MCP）
要求先 initialize 拿到 ``Mcp-Session-Id``，后续请求都得带上；之前裸 POST JSON-RPC
的写法会被直接拒（Bad Request: Missing session ID）。这里统一复用官方 SDK，
SSE / Streamable HTTP / STDIO 三种传输与桌面端本地 STATIC 凭证注入共用同一出口。

口径与云端 ``service_workflow/services/mcp_service.py`` 对齐：
- 每次现建连、用完即关（本地连接器没有可复用的长连接）；
- 认证声明校验/渲染复用 ``core.mcp_auth``（与云端同文案）；
- mcp SDK 2.x 的 Pydantic 字段是 snake_case（is_error / structured_content /
  mime_type / input_schema），1.x 是 camelCase，取值统一走 ``_pick_attr`` 双命名兼容。
"""
from __future__ import annotations

import ast
import asyncio
import base64
import inspect
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from . import mcp_auth

log = logging.getLogger("dragon.desktop.mcp_client")

# 与云端 _PROBE_TIMEOUT 同口径：握手 5 秒内没完成算超时
PROBE_TIMEOUT = 5.0

# 与云端 service_harness/agent/tools/mcp_tools.py 的 _NAME_SANITIZE 同口径
_NAME_SANITIZE = re.compile(r"[^0-9A-Za-z_]+")


# ==================== 取值兼容（mcp SDK 1.x camelCase / 2.x snake_case） ====================

def _pick_attr(obj: Any, *names: str) -> Any:
    """按候选名依次从 dict / Pydantic 模型取第一个非 None 值。

    mcp 2.x 字段改成 snake_case 后，照旧代码 ``getattr(result, "isError")`` 会静默
    拿到默认值（False/None）而不是报错——结果 isError 永远判错、structured 永远丢，
    所以这里两个命名都试，最后再兜底 model_dump(by_alias=True)。
    """
    if obj is None:
        return None
    if isinstance(obj, dict):
        for name in names:
            if obj.get(name) is not None:
                return obj[name]
        return None
    for name in names:
        try:
            value = getattr(obj, name)
        except Exception:  # noqa: BLE001
            continue
        if value is not None:
            return value
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        try:
            data = dump(by_alias=True, exclude_none=True)
        except Exception:  # noqa: BLE001
            data = None
        if isinstance(data, dict):
            for name in names:
                if data.get(name) is not None:
                    return data[name]
    return None


def _parse_json(value: Any, field: str) -> Any:
    """解析可选 JSON 字段（args 数组 / env 对象），非法时给出明确错误。"""
    if value is None:
        return None
    if isinstance(value, (list, dict)):
        return value
    if not str(value).strip():
        return None
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        try:
            return ast.literal_eval(str(value))
        except (ValueError, SyntaxError):
            raise ValueError(f"{field} 字段不是合法 JSON: {str(value)[:100]}")


def _row_value(row: dict, *keys: str) -> Any:
    for key in keys:
        if key in row and row.get(key) is not None:
            return row.get(key)
    return None


def _with_query(url: str, query: dict) -> str:
    """凭证拼进 URL query（同名 key 以凭证值为准，覆盖地址里的占位值）。"""
    if not query:
        return url
    parts = urlparse(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    keep = [(k, v) for k, v in pairs if k not in query]
    keep.extend((k, str(v)) for k, v in query.items())
    return urlunparse(parts._replace(query=urlencode(keep)))


def _http_url(row: dict, type_label: str) -> str:
    url = str(row.get("url") or "").strip()
    if not url:
        raise ValueError(f"{type_label} 连接地址不能为空")
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"{type_label} 地址需以 http:// 或 https:// 开头")
    return url


# ==================== 传输层 ====================

def _http_client(headers: dict, read_timeout: float = 120.0):
    """带默认头的异步 HTTP 客户端，供 SDK 支持 http_client 入参的版本用。

    mcp 2.x 内部用 httpx2（httpx 的异步分支）而非 httpx，传错类型不认；优先 httpx2，
    没有时退回 httpx（1.x 分支走 headers 参数通常用不到这里）。
    不读环境代理（trust_env=False），避免本机代理截走 localhost / 内网 MCP。
    """
    try:
        import httpx2 as hx
    except ImportError:  # pragma: no cover - 老 SDK 环境
        import httpx as hx
    return hx.AsyncClient(headers=headers, timeout=hx.Timeout(30.0, read=read_timeout),
                          follow_redirects=True, trust_env=False)


@asynccontextmanager
async def _streamable_http(url: str, headers: Optional[dict] = None):
    """Streamable HTTP 传输层，出口统一成 (read, write) 两路。

    mcp SDK 两个大版本的差异在这里抹平：
    - 函数名：1.x 叫 streamablehttp_client，2.x 改名 streamable_http_client；
    - 元组长度：1.x yield (read, write, get_session_id)，2.x 只 yield (read, write)；
    - 鉴权头：2.x 的签名没有 headers 参数，得自己构造 http_client 传进去；
      且 SDK 对调用方传入的 http_client **不负责关闭**，必须由我们 async with 收尾。
    """
    try:
        from mcp.client.streamable_http import streamable_http_client as client
    except ImportError:
        try:
            from mcp.client.streamable_http import streamablehttp_client as client
        except ImportError as e:  # noqa: BLE001  SDK 太老
            raise ValueError(
                'mcp SDK 版本过低，不支持 Streamable HTTP，请执行 pip install -U "mcp>=1.8"'
            ) from e
    names = set(inspect.signature(client).parameters)
    if headers and "http_client" in names:
        http_client = _http_client(headers)
        async with http_client:
            async with client(url, http_client=http_client) as streams:
                yield streams[0], streams[1]
        return
    kwargs: dict = {}
    if headers:
        if "headers" in names:
            kwargs["headers"] = headers
        else:
            raise ValueError(
                "当前 mcp SDK 的 Streamable HTTP 客户端无法注入请求头，"
                '请升级 pip install -U "mcp>=1.8"，或把该连接改走 SSE'
            )
    async with client(url, **kwargs) as streams:
        yield streams[0], streams[1]


@asynccontextmanager
async def _transports(row: dict, headers: dict, query: dict, stdio_env: dict):
    """按配置行返回传输层上下文（此时尚未建连）。"""
    try:
        from mcp.client.sse import sse_client
        from mcp.client.stdio import StdioServerParameters, stdio_client
    except ImportError as e:  # noqa: BLE001
        raise ValueError("mcp SDK 未安装，请执行 pip install mcp") from e

    type_ = mcp_auth.norm_type(row.get("type"))
    if type_ == mcp_auth.TYPE_STDIO:
        command = str(row.get("command") or "").strip()
        if not command:
            raise ValueError("STDIO 启动命令不能为空")
        cmd_args = _parse_json(_row_value(row, "args_json", "args"), "args")
        if cmd_args and not isinstance(cmd_args, list):
            raise ValueError("STDIO 参数必须是 JSON 数组格式")
        env_dict = _parse_json(_row_value(row, "env_json", "env"), "env")
        if env_dict is not None and not isinstance(env_dict, dict):
            raise ValueError("环境变量必须是 JSON 对象")
        if stdio_env:
            env_dict = {**(env_dict or {}), **{str(k): str(v) for k, v in stdio_env.items()}}
        params = StdioServerParameters(command=command,
                                       args=[str(a) for a in (cmd_args or [])],
                                       env=env_dict)
        async with stdio_client(params) as streams:
            yield streams[0], streams[1]
        return
    if type_ == mcp_auth.TYPE_SSE:
        url = _with_query(_http_url(row, "SSE"), query)
        async with sse_client(url, headers={"Accept": "text/event-stream", **headers}) as streams:
            yield streams[0], streams[1]
        return
    if type_ in (mcp_auth.TYPE_STREAMABLE_HTTP, "STREAMABLEHTTP"):
        url = _with_query(_http_url(row, "Streamable HTTP"), query)
        async with _streamable_http(url, headers) as (read, write):
            yield read, write
        return
    raise ValueError(
        f"不支持的连接类型: {row.get('type')}（可选 {'/'.join(mcp_auth.TRANSPORT_TYPES)}）"
    )


# ==================== 会话 / 工具清单 / 工具调用 ====================

@asynccontextmanager
async def session(row: dict, values_override: Optional[dict] = None):
    """建一条已完成 initialize 的 MCP 会话（SDK 自动带上 Mcp-Session-Id）。

    ``row`` 既可以是 SQLite 行（args_json/env_json/auth_config_json/auth_secret_json），
    也可以是 test_params 现造的字段字典（args/env/auth_config）。
    """
    try:
        from mcp import ClientSession
    except ImportError as e:  # noqa: BLE001
        raise ValueError("mcp SDK 未安装，请执行 pip install mcp") from e

    type_ = mcp_auth.norm_type(row.get("type"))
    auth_type = mcp_auth.norm_auth(row.get("auth_type"))
    headers: dict = {}
    query: dict = {}
    stdio_env: dict = {}
    if auth_type != mcp_auth.AUTH_NONE:
        if type_ == mcp_auth.TYPE_STDIO:
            stdio_env = mcp_auth.build_stdio_env(row, values_override)
        else:
            headers, query = mcp_auth.build_injection(row, values_override)
    async with _transports(row, headers, query, stdio_env) as (read, write):
        async with ClientSession(read, write) as sess:
            await sess.initialize()
            yield sess


def _tool_items(listed: Any, server_id: int = 0) -> list[dict]:
    """tools/list 回执 → 可序列化工具清单 [{server_id, name, description, inputSchema}]。"""
    items: list[dict] = []
    for t in (getattr(listed, "tools", None) or []):
        schema = _pick_attr(t, "input_schema", "inputSchema") or {}
        if hasattr(schema, "model_dump"):
            schema = schema.model_dump(by_alias=True, exclude_none=True)
        if not isinstance(schema, dict):
            try:
                schema = dict(schema)
            except Exception:  # noqa: BLE001
                schema = {}
        items.append({
            "server_id": server_id,
            "name": str(_pick_attr(t, "name") or ""),
            "description": str(_pick_attr(t, "description") or ""),
            "inputSchema": schema,
        })
    return items


async def list_tools(row: dict, server_id: int = 0,
                     values_override: Optional[dict] = None) -> list[dict]:
    """按配置行取工具清单（tools/list）：每次现场建连，返回可序列化 dict 列表。"""
    async with session(row, values_override) as sess:
        listed = await sess.list_tools()
    return _tool_items(listed, server_id)


def tool_result_to_dict(result: Any) -> dict:
    """CallToolResult → {content, urls, isError, structured}（与云端同形状）。"""
    texts: list[str] = []
    urls: list[str] = []
    for block in (_pick_attr(result, "content") or []):
        btype = str(_pick_attr(block, "type") or "")
        text = _pick_attr(block, "text")
        if text not in (None, ""):
            texts.append(str(text))
            continue
        if btype in ("image", "audio"):
            data = _pick_attr(block, "data")
            mime = str(_pick_attr(block, "mime_type", "mimeType") or "")
            if isinstance(data, bytes):
                data = base64.b64encode(data).decode()
            if data:
                urls.append(f"data:{mime};base64,{data}")
            texts.append(f"[{'图片' if btype == 'image' else '音频'} {mime}]".strip())
        elif btype == "resource":
            res = _pick_attr(block, "resource")
            uri = _pick_attr(res, "uri") if res is not None else _pick_attr(block, "uri")
            if uri:
                urls.append(str(uri))
            res_text = _pick_attr(res, "text") if res is not None else None
            if res_text:
                texts.append(str(res_text))
        elif btype == "resource_link":
            uri = _pick_attr(block, "uri")
            if uri:
                urls.append(str(uri))
            name = _pick_attr(block, "name")
            if name:
                texts.append(str(name))
        else:
            dump = block.model_dump() if hasattr(block, "model_dump") else block
            try:
                texts.append(json.dumps(dump, ensure_ascii=False, default=str))
            except Exception:  # noqa: BLE001
                texts.append(str(dump))
    structured = _pick_attr(result, "structured_content", "structuredContent")
    if hasattr(structured, "model_dump"):
        structured = structured.model_dump()
    return {
        "content": "\n".join(texts),
        "urls": urls,
        "isError": bool(_pick_attr(result, "is_error", "isError")),
        "structured": structured,
    }


async def call_tool(row: dict, tool_name: str, arguments: Optional[dict] = None,
                    values_override: Optional[dict] = None) -> dict:
    """调用 MCP 工具（tools/call）：每次现场建连，用完即关。"""
    async with session(row, values_override) as sess:
        result = await sess.call_tool(str(tool_name), dict(arguments or {}))
    return tool_result_to_dict(result)


# ==================== 错误格式化 / 连通性测试 ====================

def format_error(exc: BaseException) -> str:
    """把 SDK/anyio 的 ExceptionGroup 摊平成可读文案（401/403 追加排查提示）。"""
    leaves: list[str] = []

    def _walk(err: BaseException) -> None:
        children = getattr(err, "exceptions", None)
        if isinstance(children, (list, tuple)) and children:
            for child in children:
                _walk(child)
            return
        text = str(err).strip() or err.__class__.__name__
        if text not in leaves:
            leaves.append(text)

    _walk(exc)
    text = "；".join(leaves) or "连接失败"
    low = text.lower()
    if ("401" in text or "unauthorized" in low) and "认证" not in text:
        text += "（服务端要求认证：请检查该连接的认证配置与凭证）"
    elif ("403" in text or "forbidden" in low) and "认证" not in text:
        text += "（服务端拒绝访问：凭证可能无效或已过期）"
    return text


async def probe(row: dict, timeout: float = PROBE_TIMEOUT,
                values_override: Optional[dict] = None) -> dict:
    """真握手一次（initialize + tools/list），返回与云端 _probe 同形状的结果；
    成功时额外带 tools 清单（界面据此展示工具详情与做调用测试）。"""
    start = time.perf_counter()
    server_name = str(row.get("name") or "MCP Server")

    def _cost() -> int:
        return int((time.perf_counter() - start) * 1000)

    try:
        async def _handshake() -> list[dict]:
            async with session(row, values_override) as sess:
                listed = await sess.list_tools()
                return _tool_items(listed)

        tools = await asyncio.wait_for(_handshake(), timeout=timeout)
        tool_count = len(tools)
        return {"success": True, "serverName": server_name, "toolCount": tool_count,
                "tools": tools, "responseTime": _cost(),
                "errorMessage": f"连接正常，发现 {tool_count} 个工具"}
    except asyncio.TimeoutError:
        log.warning("mcp probe timeout: type=%s name=%s", row.get("type"), server_name)
        return {"success": False, "serverName": server_name, "toolCount": 0,
                "responseTime": _cost(),
                "errorMessage": f"连接超时（{timeout}s）：服务器未在时限内完成握手"}
    except mcp_auth.McpAuthError as e:
        log.warning("mcp probe auth blocked: %s", e)
        return {"success": False, "serverName": server_name, "toolCount": 0,
                "responseTime": _cost(), "errorMessage": str(e),
                "authRequired": bool(e.needs_auth), "authCode": e.code}
    except Exception as e:  # noqa: BLE001
        msg = format_error(e)
        log.warning("mcp probe failed: %s", msg)
        return {"success": False, "serverName": server_name, "toolCount": 0,
                "responseTime": _cost(), "errorMessage": msg or "连接失败"}


async def test_params(name: Optional[str] = None, type_: str = "SSE",
                      url: Optional[str] = None, command: Optional[str] = None,
                      args: Any = None, env: Any = None,
                      auth_type: Optional[str] = None, auth_config: Any = None,
                      auth_values: Optional[dict] = None,
                      auth_scope: Optional[str] = None) -> dict:
    """按表单参数测试连接（不落库）：口径镜像云端 McpServerService.test_params。"""
    server_name = name or "MCP Server"
    t = mcp_auth.norm_type(type_)
    if t not in mcp_auth.TRANSPORT_TYPES:
        return {"success": False, "serverName": server_name, "toolCount": 0,
                "responseTime": 0,
                "errorMessage":
                    f"不支持的连接类型: {type_}（可选 {'/'.join(mcp_auth.TRANSPORT_TYPES)}）"}
    try:
        args_text = args if (isinstance(args, str) or args is None) \
            else json.dumps(args, ensure_ascii=False)
        env_text = env if (isinstance(env, str) or env is None) \
            else json.dumps(env, ensure_ascii=False)
        if auth_type is None:
            real_type = mcp_auth.AUTH_NONE
            cfg_obj: dict = {}
            scope = mcp_auth.SCOPE_SHARED
        else:
            cfg_raw = auth_config if auth_config is not None else {}
            checked = mcp_auth.normalize_connector_auth(
                t, auth_type, cfg_raw, auth_scope, bool(url))
            real_type = checked["authType"]
            cfg_obj = checked["authConfig"]
            scope = checked["authScope"]
    except mcp_auth.McpAuthError as e:
        return {"success": False, "serverName": server_name, "toolCount": 0,
                "responseTime": 0, "errorMessage": str(e)}
    if real_type in (mcp_auth.AUTH_OAUTH, mcp_auth.AUTH_DEVICE, mcp_auth.AUTH_CLI):
        return {"success": False, "serverName": server_name, "toolCount": 0,
                "responseTime": 0, "authRequired": True, "authCode": "MCP_AUTH_REQUIRED",
                "errorMessage":
                    f"{real_type} 认证需先保存连接并完成登录认证，再回来测试"
                    "（令牌按用户存在凭证库里，表单未保存时无从取得）"}
    values = None
    if real_type == mcp_auth.AUTH_STATIC and auth_values:
        values = mcp_auth.clean_static_values(auth_values)
    row = {
        "name": server_name, "type": t, "url": url or "",
        "command": command or "", "args_json": args_text or "", "env_json": env_text or "",
        "auth_type": real_type,
        "auth_config_json": json.dumps(cfg_obj, ensure_ascii=False),
        "auth_scope": scope,
        "auth_secret_json": json.dumps(values or {}, ensure_ascii=False),
    }
    return await probe(row, timeout=PROBE_TIMEOUT, values_override=values)


# ==================== 工具命名（与云端 mcp_tools.py 同口径） ====================

def tool_slug(name: Any, fallback: Any = "") -> str:
    """服务名 → 工具名里的段（只留字母数字下划线，空则用 fallback 如 id）。"""
    text = _NAME_SANITIZE.sub("_", str(name or "")).strip("_")[:24].strip("_")
    if text:
        return text
    fb = _NAME_SANITIZE.sub("_", str(fallback or "")).strip("_")[:24].strip("_")
    return fb or "server"


def sanitize_tool_name(name: Any, max_len: int = 48) -> str:
    text = _NAME_SANITIZE.sub("_", str(name or "")).strip("_")
    return text[:max_len].strip("_") or "tool"
