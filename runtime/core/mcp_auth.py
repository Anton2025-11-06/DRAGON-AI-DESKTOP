# -*- coding: utf-8 -*-
"""MCP 连接认证：桌面端轻量镜像（口径与云端 service_workflow/services/mcp_auth.py 一致）。

云端支持 5 种认证方式，桌面端的表单、校验、本地 STATIC 注入都按同一套规则走：
- NONE   直连不带凭证；
- STATIC 静态凭证 → 按 headers/query 映射注入，或 STDIO 转环境变量；
- OAUTH / DEVICE / CLI：凭证与授权流程都在云端（桌面端通过云代理调用，本地不做回调服务）。

凭证归属：SHARED 连接级共用（值存 mcp_connectors.auth_secret_json，绝不下发接口）；
USER 每人一份（云端在凭证表里按用户存，桌面端本地只有单用户，STATIC 时同样存
auth_secret_json）。OAuth/设备码/CLI 一律强制 USER。

注意：桌面端不做本地 OAuth 回调/设备码/CLI 沙箱，这三类认证只在连接器已关联云端
（cloud_id 存在）时由云端流程完成；本地连接器请先「保存并同步到云端」。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

# ==================== 常量（与云端逐字对齐） ====================

AUTH_NONE = "NONE"
AUTH_STATIC = "STATIC"
AUTH_OAUTH = "OAUTH"
AUTH_DEVICE = "DEVICE"
AUTH_CLI = "CLI"
AUTH_TYPES = (AUTH_NONE, AUTH_STATIC, AUTH_OAUTH, AUTH_DEVICE, AUTH_CLI)

SCOPE_SHARED = "SHARED"
SCOPE_USER = "USER"

ENV_MASK = "***"
_ENV_SECRET_RE = re.compile(r"SECRET|TOKEN|PASSWORD|CREDENTIAL|KEY", re.I)
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CLI_CODE_PARAM_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,40}")

TYPE_SSE = "SSE"
TYPE_STREAMABLE_HTTP = "STREAMABLE_HTTP"
TYPE_STDIO = "STDIO"
TRANSPORT_TYPES = (TYPE_SSE, TYPE_STREAMABLE_HTTP, TYPE_STDIO)


def norm_type(type_: Any) -> str:
    """连接类型归一：存小写/中划线写法（streamable-http）也能认。"""
    return str(type_ or TYPE_SSE).strip().upper().replace("-", "_")


def norm_auth(type_: Any) -> str:
    """认证方式归一：小写/中划线（mcp-oauth）也能认，未知值回 NONE。"""
    text = str(type_ or AUTH_NONE).strip().upper().replace("-", "_")
    return text if text in AUTH_TYPES else AUTH_NONE


def norm_scope(scope: Any) -> str:
    text = str(scope or SCOPE_SHARED).strip().upper()
    return text if text in (SCOPE_SHARED, SCOPE_USER) else SCOPE_SHARED


class McpAuthError(ValueError):
    """认证类错误：needs_auth=True 表示用户去页面认证就能解决（不是配置写错）。"""

    def __init__(self, message: str, *, needs_auth: bool = False, code: str = "MCP_AUTH"):
        super().__init__(message)
        self.code = code
        self.needs_auth = needs_auth


# ==================== JSON 读写 ====================

def parse_obj(raw: Any, label: str = "auth_config") -> dict:
    """对象/JSON 文本 → dict（表单传对象或字符串都接，非法按配置错误抛出）。"""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as e:
            raise McpAuthError(f"{label} 不是合法的 JSON 对象：{e}") from e
        if not isinstance(data, dict):
            raise McpAuthError(f"{label} 必须是 JSON 对象")
        return data
    raise McpAuthError(f"{label} 必须是 JSON 对象")


def soft_loads(raw: Any) -> dict:
    """只读口径宽容版：脏数据回空对象而不是让整页列表 500。"""
    if isinstance(raw, dict):
        return dict(raw)
    try:
        return parse_obj(raw, "auth_config")
    except McpAuthError:
        return {}


# ==================== 声明校验（与云端 validate_auth_config 同规则同文案） ====================

def validate_auth_config(auth_type: str, auth_config: Optional[dict],
                         auth_scope: str, has_url: bool) -> dict:
    type_ = norm_auth(auth_type)
    scope = str(auth_scope or SCOPE_SHARED).strip().upper() or SCOPE_SHARED
    if type_ in (AUTH_OAUTH, AUTH_DEVICE, AUTH_CLI):
        scope = SCOPE_USER
    elif scope not in (SCOPE_SHARED, SCOPE_USER):
        raise McpAuthError(f"凭证归属不支持: {auth_scope}（可选 {SCOPE_SHARED}/{SCOPE_USER}）")
    cfg = dict(auth_config or {})
    if type_ == AUTH_NONE:
        return {"authType": AUTH_NONE, "authConfig": {}, "authScope": SCOPE_SHARED}
    if type_ == AUTH_STATIC:
        fields = cfg.get("fields") or []
        if not isinstance(fields, list) or not fields:
            raise McpAuthError("静态凭证至少要声明一个字段（fields）")
        keys: list = []
        for f in fields:
            key = str((f or {}).get("key") if isinstance(f, dict) else "").strip()
            if not key:
                raise McpAuthError("静态凭证字段缺少 key")
            keys.append(key)
        if len(set(keys)) != len(keys):
            raise McpAuthError("静态凭证字段 key 重复")
        headers = cfg.get("headers") or {}
        query = cfg.get("query") or {}
        if not isinstance(headers, dict) or not isinstance(query, dict):
            raise McpAuthError("headers/query 必须是 JSON 对象")
        if not headers and not query:
            raise McpAuthError("静态凭证要声明注入位置（headers 或 query 至少一项）")
        for where, mapping in (("headers", headers), ("query", query)):
            for name, rule in mapping.items():
                field = str((rule or {}).get("field") if isinstance(rule, dict) else "").strip()
                if field and field not in keys:
                    raise McpAuthError(f"{where}.{name} 引用的字段 {field!r} 不在 fields 声明里")
        return {"authType": AUTH_STATIC, "authConfig": cfg, "authScope": scope}
    if type_ == AUTH_CLI:
        for key in ("authUrlDomain", "checkCommand", "installCommand", "loginCommand",
                    "logoutCommand", "pathExtra", "scanHint", "statusCommand",
                    "loginCodeParam", "tokenCommand", "tokenField", "tokenPath"):
            if cfg.get(key) is not None and not isinstance(cfg.get(key), str):
                raise McpAuthError(f"CLI 认证声明的 {key} 必须是字符串命令或文案")
        code_param = cfg.get("loginCodeParam")
        if isinstance(code_param, str) and code_param.strip() \
                and not _CLI_CODE_PARAM_RE.fullmatch(code_param.strip()):
            raise McpAuthError(f"CLI 认证声明的 loginCodeParam 不是合法的参数名: {code_param}")
        env = cfg.get("loginEnv")
        if env is not None:
            if not isinstance(env, dict) or len(env) > 20:
                raise McpAuthError("CLI 认证声明的 loginEnv 必须是不超过 20 项的 JSON 对象")
            for name, value in env.items():
                if not _ENV_NAME_RE.fullmatch(str(name)):
                    raise McpAuthError(f"CLI 认证声明的环境变量名不合法: {name}")
                if isinstance(value, bool) or not isinstance(value, (str, int, float)) \
                        or len(str(value)) > 500:
                    raise McpAuthError(
                        f"CLI 认证声明的环境变量 {name} 的值要是不超过 500 字的标量")
            cfg["loginEnv"] = {str(k): str(v) for k, v in env.items()}
        if not str(cfg.get("loginCommand") or "").strip():
            raise McpAuthError("CLI 托管认证必须声明登录命令（loginCommand）")
        if not str(cfg.get("statusCommand") or "").strip():
            raise McpAuthError("CLI 托管认证必须声明状态命令（statusCommand）：没有它判不了登录是否完成")
        if cfg.get("statusMatchJson") is not None and not isinstance(cfg.get("statusMatchJson"), dict):
            raise McpAuthError("CLI 认证声明的 statusMatchJson 必须是 JSON 对象")
        pattern = str(cfg.get("statusMatch") or "").strip()
        if pattern:
            try:
                re.compile(pattern)
            except re.error as e:
                raise McpAuthError(f"statusMatch 不是合法的正则：{e}") from e
        elif not cfg.get("statusMatchJson"):
            raise McpAuthError("CLI 托管认证要声明登录判据（statusMatch 正则 或 statusMatchJson 键值）")
        return {"authType": AUTH_CLI, "authConfig": cfg, "authScope": SCOPE_USER}
    if not has_url and not str(cfg.get("issuer") or "").strip():
        raise McpAuthError(f"{type_} 认证需要连接地址（用于发现授权服务器）或手填 issuer")
    return {"authType": type_, "authConfig": cfg, "authScope": scope}


def normalize_connector_auth(type_: str, auth_type: Any, auth_config: Any,
                             auth_scope: Any, has_url: bool,
                             old_cfg: Optional[dict] = None) -> dict:
    """桌面表单保存口径：校验 + STDIO 限制 + 脱敏字段回填（与云端 _validated_auth 同规则）。

    返回 {authType, authConfig, authScope}，可直接落库（authConfig 已是可存储形态）。
    """
    cfg_obj = parse_obj(auth_config, "认证配置")
    checked = validate_auth_config(auth_type, cfg_obj, auth_scope or SCOPE_SHARED, has_url)
    if norm_type(type_) == TYPE_STDIO and checked["authType"] in (AUTH_OAUTH, AUTH_DEVICE):
        raise McpAuthError("STDIO 连接不支持 OAuth/设备码认证（无浏览器回跳地址），请改用静态凭证")
    cfg = checked["authConfig"]
    # hasClientSecret 是下发时才添的只读标记，表单原样带回来不该当业务数据
    cfg.pop("hasClientSecret", None)
    old_cfg = old_cfg or {}
    old_env = old_cfg.get("loginEnv")
    checked_env = cfg.get("loginEnv")
    if isinstance(checked_env, dict) and isinstance(old_env, dict):
        for k, v in checked_env.items():
            if v == ENV_MASK and old_env.get(k):
                checked_env[k] = old_env[k]
    if checked["authType"] in (AUTH_OAUTH, AUTH_DEVICE):
        old_secret = str(old_cfg.get("clientSecret") or "")
        old_has = bool(old_cfg.get("hasClientSecret")) or bool(old_secret)
        submitted = cfg.get("clientSecret")
        if old_secret and (submitted is None
                           or str(submitted).strip() == ENV_MASK):
            cfg["clientSecret"] = old_secret
        elif submitted is None and old_has:
            # 云端同步下来的配置不含 clientSecret，只带 hasClientSecret 标记：
            # 本地保留该标记，页面据此显示「已配置（留空不改动）」
            cfg["hasClientSecret"] = True
        elif str(submitted).strip() == ENV_MASK:
            cfg.pop("clientSecret", None)
            if old_has:
                cfg["hasClientSecret"] = True
    return checked


def public_config(cfg: Optional[dict]) -> dict:
    """auth_config 下发前端前的脱敏：密钥只回布尔，loginEnv 敏感键值打码。"""
    out = dict(cfg or {})
    out["hasClientSecret"] = (bool(str(out.get("clientSecret") or "").strip())
                              or bool(out.get("hasClientSecret")))
    out.pop("clientSecret", None)
    env = out.get("loginEnv")
    if isinstance(env, dict):
        out["loginEnv"] = {k: (ENV_MASK if _ENV_SECRET_RE.search(str(k)) and str(v).strip() else v)
                           for k, v in env.items()}
    return out


# ==================== 静态凭证渲染与注入 ====================

def _render(values: dict, rule: dict) -> str:
    template = str(rule.get("template") or "").strip()
    if template:
        out = template
        for key, val in values.items():
            out = out.replace(f"${{{key}}}", str(val))
        return out.strip()
    field = str(rule.get("field") or "").strip()
    raw = values.get(field)
    if raw in (None, ""):
        return ""
    return f"{rule.get('prefix') or ''}{raw}"


def mapping_values(cfg: dict, values: dict) -> tuple:
    """声明 + 值 → (headers, query)，任一映射项取不到值就丢掉该项。"""
    headers = {}
    for name, rule in (cfg.get("headers") or {}).items():
        v = _render(values, rule if isinstance(rule, dict) else {})
        if v:
            headers[str(name)] = v
    query = {}
    for name, rule in (cfg.get("query") or {}).items():
        v = _render(values, rule if isinstance(rule, dict) else {})
        if v:
            query[str(name)] = v
    return headers, query


def missing_static_fields(cfg: dict, values: dict) -> list:
    """声明里标了必填、但当前取不到值的字段。"""
    out: list = []
    for item in cfg.get("fields") or []:
        f = item if isinstance(item, dict) else {}
        key = str(f.get("key") or "").strip()
        if key and f.get("required", True) and not str((values or {}).get(key) or "").strip():
            out.append(key)
    return sorted(out)


def local_static_values(row: dict) -> dict:
    return soft_loads(row.get("auth_secret_json"))


def build_injection(row: dict, values_override: Optional[dict] = None) -> tuple:
    """按认证方式算出该带的 (headers, query)；本地只直连 NONE 与 STATIC。"""
    name = str(row.get("name") or "")
    type_ = norm_auth(row.get("auth_type"))
    if type_ == AUTH_NONE:
        return {}, {}
    cfg = soft_loads(row.get("auth_config_json") or row.get("auth_config"))
    if type_ == AUTH_STATIC:
        values = values_override if values_override is not None else local_static_values(row)
        values = {str(k): str(v) for k, v in (values or {}).items()
                  if v not in (None, "")}
        headers, query = mapping_values(cfg, values)
        if not headers and not query:
            raise McpAuthError(f"MCP 连接「{name}」的静态凭证还没填写完整",
                               needs_auth=True, code="MCP_AUTH_REQUIRED")
        return headers, query
    raise McpAuthError(
        f"MCP 连接「{name}」使用 {type_} 认证，桌面直连无法提供凭证；"
        "请确认已同步到云端并通过云端代理调用",
        needs_auth=True, code="MCP_AUTH_REQUIRED")


def build_stdio_env(row: dict, values_override: Optional[dict] = None) -> dict:
    """STDIO 子进程的环境变量注入（字段名即环境变量名）。"""
    name = str(row.get("name") or "")
    type_ = norm_auth(row.get("auth_type"))
    if type_ == AUTH_NONE:
        return {}
    cfg = soft_loads(row.get("auth_config_json") or row.get("auth_config"))
    if type_ == AUTH_STATIC:
        values = values_override if values_override is not None else local_static_values(row)
        values = {str(k): str(v) for k, v in (values or {}).items()
                  if v not in (None, "")}
        env = {str(k).upper(): str(v) for k, v in values.items() if v not in (None, "")}
        for key, rule in (cfg.get("query") or {}).items():
            v = _render(values, rule if isinstance(rule, dict) else {})
            if v:
                env[str(key).upper()] = v
        if not env:
            raise McpAuthError(f"MCP 连接「{name}」的静态凭证还没填写完整",
                               needs_auth=True, code="MCP_AUTH_REQUIRED")
        return env
    raise McpAuthError(
        f"MCP 连接「{name}」使用 {type_} 认证，桌面直连无法提供凭证",
        needs_auth=True, code="MCP_AUTH_REQUIRED")


def local_auth_status(row: dict) -> dict:
    """本地连接器的认证状态（形状对齐云端 auth_status；本地没有 token 表）。"""
    type_ = norm_auth(row.get("auth_type"))
    scope = norm_scope(row.get("auth_scope"))
    cfg = soft_loads(row.get("auth_config_json"))
    out = {
        "authType": type_, "authScope": scope,
        "authConfig": public_config(cfg), "needsAuth": type_ != AUTH_NONE,
        "authorized": False, "expired": False, "expiresAt": None, "canRefresh": False,
        "missingFields": [],
    }
    if type_ == AUTH_NONE:
        out.update(needsAuth=False, authorized=True)
        return out
    if type_ == AUTH_STATIC:
        values = local_static_values(row)
        out["missingFields"] = missing_static_fields(cfg, values)
        out["authorized"] = bool(values) and not out["missingFields"]
        return out
    return out


def clean_static_values(values: dict) -> dict:
    return {str(k).strip(): str(v) for k, v in (values or {}).items()
            if str(k).strip() and v not in (None, "")}
