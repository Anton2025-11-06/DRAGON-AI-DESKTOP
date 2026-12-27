# -*- coding: utf-8 -*-
"""云端 AI 中台 API 客户端（桌面端与云端统一账号/知识库/技能/编排的桥梁）。

云端网关口径：``/api/{service}/{path}``，JWT 放在 ``Authorization: Bearer <token>``，
响应统一 ``{"code":200,"message":"success","data":...}``。
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Optional

import httpx

from . import config, db


# 云端 TokenCheckMiddleware 的 403 文案：token 过期/签名不符、被踢下线（Redis 登录态没了）、没带 token
AUTH_LOST_HINTS = ("无效的登录凭证", "登录已失效", "未登录")
AUTH_EXPIRED_MESSAGE = "云端登录已过期，请到「设置与账号」重新登录云端账号"
AUTH_MISSING_MESSAGE = "尚未登录云端账号，请先到「设置与账号」登录"


class CloudError(Exception):
    def __init__(self, message: str = "", *, status: Optional[int] = None,
                 auth_expired: bool = False, code: Optional[int] = None):
        super().__init__(message)
        self.status = status
        # True：手上有 token 但云端判定已失效（过期/被踢），本地 token 已被清掉
        self.auth_expired = auth_expired
        # ApiResponse.code：云端错误一律 HTTP 200，业务码只体现在 body.code；
        # call-tool 的工具 isError 回 500，要能和 400 的认证/业务错误区分开
        self.code = code


def jwt_exp(token: str) -> Optional[int]:
    """读取 JWT 载荷里的 exp（秒级时间戳）：只解析不验签，非 JWT 或无 exp 返回 None。"""
    try:
        payload = str(token or "").split(".")[1]
        payload += "=" * (-len(payload) % 4)
        exp = json.loads(base64.urlsafe_b64decode(payload)).get("exp")
        return int(exp) if exp else None
    except Exception:  # noqa: BLE001
        return None


def _int(value, default: int = 0) -> int:
    """云端分页字段偶尔是字符串或干脆缺省：拿不准的一律给个能用的默认值。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class CloudClient:
    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None):
        self.base_url = (base_url or db.get_setting("cloudUrl", config.DEFAULT_CLOUD_URL)).rstrip("/")
        self.token = token if token is not None else db.get_setting("cloudToken", "")

    def _headers(self) -> dict:
        h = {"Accept": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    @staticmethod
    def _detail_of(resp: httpx.Response) -> str:
        """云端错误回执里的业务 message（统一 ApiResponse 的 message 字段）。"""
        try:
            body = resp.json()
            if isinstance(body, dict):
                return str(body.get("message") or "")
        except ValueError:
            pass
        return ""

    def _drop_stale_token(self, stale: str) -> None:
        """清掉已失效的 token（保留 cloudUser 供登录页预填用户名）；
        DB 里若已被别的进程换成新 token（重新登录过），不能误清。"""
        if stale and db.get_setting("cloudToken", "") == stale:
            db.set_setting("cloudToken", "")
            db.set_setting("cloudAuthExpired", True)

    def _raise_http_error(self, resp: httpx.Response) -> None:
        """HTTP >= 400 统一出口：
        - 云端 403 登录失效（过期/被踢/没带 token）翻成人话并清本地陈旧 token；
        - 其余取业务 message（如「账号或密码错误！」），没有 message 才回原始回执。"""
        detail = self._detail_of(resp)
        if resp.status_code in (401, 403) and any(h in detail for h in AUTH_LOST_HINTS):
            had_token = bool(self.token)
            if had_token:
                stale = self.token
                self.token = ""
                self._drop_stale_token(stale)
            # 并发请求里第一条已把 token 清掉时，后续请求不能再退回「未登录」：
            # 只要曾有登录态过期，统一说过期，免得页面文案前后矛盾
            expired = had_token or bool(db.get_setting("cloudAuthExpired", False))
            raise CloudError(AUTH_EXPIRED_MESSAGE if expired else AUTH_MISSING_MESSAGE,
                             status=resp.status_code, auth_expired=expired)
        raise CloudError(detail or f"云端 HTTP {resp.status_code}: {resp.text[:300]}",
                         status=resp.status_code)

    async def _request(self, method: str, path: str, *, json: Any = None,
                       params: Optional[dict] = None, data: Any = None,
                       files: Any = None, timeout: float = 30.0) -> Any:
        url = self.base_url + (path if path.startswith("/api/") else "/api" + path)
        async with httpx.AsyncClient(timeout=timeout, headers=self._headers()) as client:
            try:
                resp = await client.request(method, url, json=json, params=params,
                                            data=data, files=files)
            except httpx.HTTPError as e:
                raise CloudError(f"无法连接云端 {self.base_url}：{e}") from e
        if resp.status_code >= 400:
            self._raise_http_error(resp)
        try:
            body = resp.json()
        except ValueError:
            return {"raw": resp.text}
        if isinstance(body, dict) and "code" in body:
            if int(body.get("code", 0)) != 200:
                raise CloudError(str(body.get("message") or "云端请求失败"),
                                 code=int(body.get("code", 0)) or None)
            return body.get("data")
        return body

    # ==================== 账号 ====================

    async def login(self, username: str, password: str) -> dict:
        data = await self._request("POST", "/login/login",
                                   json={"username": username, "password": password})
        token = data.get("token") if isinstance(data, dict) else None
        if token:
            self.token = token
            db.set_setting("cloudToken", token)
            db.set_setting("cloudUser", data.get("user") or {"username": username})
            db.set_setting("cloudUrl", self.base_url)
            db.set_setting("cloudAuthExpired", False)
        return data

    async def logout(self) -> None:
        try:
            await self._request("POST", "/login/logout")
        finally:
            self.token = ""
            db.set_setting("cloudToken", "")
            db.set_setting("cloudUser", None)
            db.set_setting("cloudAuthExpired", False)

    async def me(self) -> dict:
        return await self._request("GET", "/system/users/me/info")

    # ==================== 知识库 ====================

    async def knowledge_bases(self, current: int = 1, size: int = 100) -> list[dict]:
        data = await self._request("POST", "/rag/knowledge-bases/page",
                                   json={"current": current, "size": size})
        if isinstance(data, dict):
            return data.get("records") or data.get("items") or []
        return data or []

    async def knowledge_options(self) -> list[dict]:
        return await self._request("GET", "/rag/knowledge-bases/options") or []

    async def upload_doc(self, kb_id: int, filename: str, content: bytes) -> Any:
        # 云端：POST /api/rag/knowledge-bases/{kb_id}/documents/upload，字段名 files（多文件）
        return await self._request("POST", f"/rag/knowledge-bases/{kb_id}/documents/upload",
                                   files={"files": (filename, content)}, timeout=120.0)

    # 还在跑的解析态（对齐 rag_constant.DOC_STATUS_RUNNING_ALL）：界面据此决定要不要轮询
    DOC_RUNNING = ("PENDING", "PARSING", "ANALYZING", "PROCESSING")

    async def docs_page(self, kb_id: int, current: int = 1, size: int = 20,
                        name: str = "") -> dict:
        """库内文档分页：云端只有 POST documents/page 这一口（没有 GET 列表）。

        入参 {current,size,name}：name 是「标题或原始文件名」的模糊匹配（云端两个字段
        一起 like，只按标题筛会搜不到没改过名的文档）；size 卡 100 上限，云端同样有上限。
        回执 {records,total,current,size} 归一化成 {items,total,current,size,running}，
        行字段原样透出（驼峰），不在桌面侧再翻一遍名字——云端行上字段多，翻译表只会先烂掉。
        """
        body = {"current": max(1, _int(current, 1)), "size": min(100, max(1, _int(size, 20)))}
        if name:
            body["name"] = str(name)[:255]
        data = await self._request("POST",
                                   f"/rag/knowledge-bases/{int(kb_id)}/documents/page",
                                   json=body, timeout=20.0)
        page = data if isinstance(data, dict) else {
            "records": data if isinstance(data, list) else []}
        rows = [r for r in (page.get("records") or page.get("items") or []) if isinstance(r, dict)]
        running = any(str(r.get("status") or "").upper() in self.DOC_RUNNING for r in rows)
        return {"items": rows,
                "total": _int(page.get("total"), len(rows)) or len(rows),
                "current": _int(page.get("current"), body["current"]) or body["current"],
                "size": _int(page.get("size"), body["size"]) or body["size"],
                "running": running}

    async def retrieve(self, query: str, kb_ids: list[int], top_k: int = 8) -> dict:
        return await self._request("POST", "/rag/retrieve",
                                   json={"query": query, "kbIds": kb_ids, "topK": top_k})

    async def doc_original(self, doc_id: int) -> dict:
        """文档原件预览（云端按 preview ACL 签临时地址）。

        回 {docId, docName, fileName, fileExt, fileSize, contentType, mediaType, url}。
        """
        return await self._request("GET", f"/rag/documents/{int(doc_id)}/original") or {}

    async def doc_content(self, doc_id: int) -> dict:
        """解析后正文：云端把全部切片按序拼成一条 markdown 风味文本（不截断）。"""
        return await self._request("GET", f"/rag/documents/{int(doc_id)}/content",
                                   timeout=60.0) or {}

    async def download_to(self, url: str, dest: str | Path,
                          *, max_bytes: int = 300 * 1024 * 1024) -> int:
        """流式下载 OSS 签名地址到本地文件（先写 .part 再原子替换）。

        不能带 JWT：签名已在 URL 查询串里，带 Authorization 反而会被对象存储拒。
        """
        dest = Path(dest)
        tmp = dest.with_name(dest.name + ".part")
        try:
            timeout = httpx.Timeout(120.0, connect=20.0)
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                async with client.stream("GET", url) as resp:
                    if resp.status_code >= 400:
                        raise CloudError(f"原件下载失败 HTTP {resp.status_code}")
                    total = 0
                    with tmp.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(64 * 1024):
                            total += len(chunk)
                            if total > max_bytes:
                                raise CloudError(f"原件超过 {max_bytes // 1024 // 1024}MB，暂不支持本地预览")
                            fh.write(chunk)
            tmp.replace(dest)
            return total
        except httpx.HTTPError as e:
            raise CloudError(f"无法下载原件：{e}") from e
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    # ==================== 技能仓库 ====================

    async def skills_page(self, current: int = 1, size: int = 100) -> list[dict]:
        """云端技能仓库全量列表。

        /workflow/skills/page 是分页口（缺省 size=10）：只看第一页会漏掉一页之外的
        技能，按 total 翻页拉全（单页上限 100，最多 50 页封顶防云端异常死循环）。
        """
        rows: list[dict] = []
        page = max(1, _int(current, 1))
        size = min(100, max(1, _int(size, 100)))
        for _ in range(50):
            data = await self._request("GET", "/workflow/skills/page",
                                       params={"current": page, "size": size})
            if not isinstance(data, dict):
                rows.extend(data or [])
                break
            batch = data.get("records") or data.get("items") or []
            rows.extend(batch)
            total = _int(data.get("total"), 0)
            if len(batch) < size or (total and len(rows) >= total):
                break
            page += 1
        return rows

    async def skill_download(self, skill_id: int) -> bytes:
        url = self.base_url + f"/api/workflow/skills/{skill_id}/download"
        async with httpx.AsyncClient(timeout=60.0, headers=self._headers()) as client:
            resp = await client.get(url)
            if resp.status_code >= 400:
                self._raise_http_error(resp)
            return resp.content

    async def skill_upload(self, name: str, code: str, description: str,
                           zip_bytes: bytes, category: str = "") -> Any:
        return await self._request("POST", "/workflow/skills/upload",
                                   data={"name": name, "code": code,
                                         "description": description or name,
                                         "category": category},
                                   files={"file": (f"{code}.zip", zip_bytes,
                                                   "application/zip")},
                                   timeout=120.0)

    async def skill_replace(self, skill_id: int, name: str, description: str,
                            zip_bytes: bytes, category: str = "") -> Any:
        """已同步过的技能再次推送：走云端 zip 替换口，避免「技能标识已存在」。"""
        return await self._request("PUT", f"/workflow/skills/{skill_id}/upload",
                                   data={"name": name, "description": description or name,
                                         "category": category},
                                   files={"file": (f"{name}.zip", zip_bytes,
                                                   "application/zip")},
                                   timeout=120.0)

    # ==================== 编排智能体（桌面/云端共享同一份元数据） ====================

    # 云端单智能体路由前缀是 /orch/agent，桌面端模式名是 single
    ORCH_PATH = {"single": "agent", "team": "team", "goal": "goal", "sop": "sop"}

    @classmethod
    def _orch_path(cls, mode: str) -> str:
        return cls.ORCH_PATH.get(mode, mode)

    async def orch_page(self, mode: str, page: int = 1, page_size: int = 100) -> list[dict]:
        data = await self._request("GET", f"/harness/orch/{self._orch_path(mode)}/page",
                                   params={"page": page, "page_size": page_size})
        if isinstance(data, dict):
            return data.get("records") or data.get("items") or []
        return data or []

    async def orch_create(self, mode: str, body: dict) -> Any:
        return await self._request("POST", f"/harness/orch/{self._orch_path(mode)}/create",
                                   json=body)

    async def orch_update(self, mode: str, config_id: int, body: dict) -> Any:
        """已同步过的编排再次推送：走云端 modify 口，避免重复创建。"""
        return await self._request("PUT",
                                   f"/harness/orch/{self._orch_path(mode)}/{config_id}/modify",
                                   json=body)

    async def orch_detail(self, mode: str, config_id: int) -> dict:
        return await self._request("GET",
                                   f"/harness/orch/{self._orch_path(mode)}/{config_id}/detail")

    # ==================== 深度探索挂载选项 & 云端模式 ====================

    async def options(self, kind: str) -> list[dict]:
        data = await self._request("GET", f"/harness/options/{kind}")
        if isinstance(data, list):
            return data
        return (data or {}).get("items") or []

    # ---- 云端 MCP 连接器（管理接口 / 认证代理 / 工具调用）----

    async def mcp_connectors_page(self, current: int = 1, size: int = 200) -> list[dict]:
        """云端 MCP 连接全量清单（管理页口径）：含 url / authType / authScope / authConfig 等完整字段。

        options("mcp") 只是给下拉用的摘要（没有 url / authConfig），同步云端必须走这个分页口。
        """
        data = await self._request("POST", "/workflow/mcp-server/page",
                                   json={"current": max(1, _int(current, 1)),
                                         "size": min(200, max(1, _int(size, 200)))})
        if isinstance(data, dict):
            rows = data.get("records") or data.get("items") or []
        else:
            rows = data or []
        return [r for r in rows if isinstance(r, dict)]

    async def mcp_server_create(self, body: dict) -> Any:
        return await self._request("POST", "/workflow/mcp-server/create", json=body)

    async def mcp_server_modify(self, mcp_id: int, body: dict) -> Any:
        return await self._request("PUT", f"/workflow/mcp-server/{int(mcp_id)}/modify", json=body)

    async def mcp_server_test_params(self, body: dict) -> dict:
        return await self._request("POST", "/workflow/mcp-server/test-params", json=body,
                                   timeout=30.0) or {}

    async def mcp_server_test_by_id(self, mcp_id: int) -> dict:
        return await self._request("POST", f"/workflow/mcp-server/{int(mcp_id)}/test-connection",
                                   timeout=30.0) or {}

    async def mcp_tools(self, mcp_id: int) -> list[dict]:
        data = await self._request("GET", f"/workflow/mcp-server/{int(mcp_id)}/tools",
                                   timeout=60.0)
        return [t for t in data if isinstance(t, dict)] if isinstance(data, list) else []

    async def mcp_call_tool(self, mcp_id: int, tool_name: str,
                            arguments: Optional[dict] = None) -> dict:
        """云端代理调用 MCP 工具；isError 时云端回 code=500（CloudError.code=500，message=错误内容）。"""
        return await self._request("POST", f"/workflow/mcp-server/{int(mcp_id)}/call-tool",
                                   json={"tool_name": str(tool_name),
                                         "arguments": dict(arguments or {})},
                                   timeout=120.0) or {}

    def mcp_oauth_callback(self) -> str:
        return self.base_url + "/api/workflow/mcp-auth/oauth/callback"

    async def mcp_auth_status(self, mcp_id: int) -> dict:
        return await self._request("GET", f"/workflow/mcp-auth/{int(mcp_id)}/status") or {}

    async def mcp_auth_connect(self, mcp_id: int, redirect_uri: str = "") -> dict:
        """发起现场认证（分派 STATIC/OAUTH/DEVICE/NONE）；必须显式给回跳地址。"""
        return await self._request("POST", f"/workflow/mcp-auth/{int(mcp_id)}/connect",
                                   json={"redirect_uri": redirect_uri or self.mcp_oauth_callback()},
                                   timeout=60.0) or {}

    async def mcp_auth_poll(self, mcp_id: int) -> dict:
        return await self._request("POST", f"/workflow/mcp-auth/{int(mcp_id)}/poll",
                                   timeout=60.0) or {}

    async def mcp_auth_values(self, mcp_id: int, values: dict) -> dict:
        return await self._request("POST", f"/workflow/mcp-auth/{int(mcp_id)}/values",
                                   json={"values": values or {}}) or {}

    async def mcp_auth_revoke(self, mcp_id: int) -> Any:
        return await self._request("DELETE", f"/workflow/mcp-auth/{int(mcp_id)}")

    async def mcp_auth_discover(self, url: str, auth_type: str,
                                auth_config: Optional[dict] = None) -> dict:
        return await self._request("POST", "/workflow/mcp-auth/discover",
                                   json={"url": url or "", "auth_type": auth_type or "OAUTH",
                                         "auth_config": auth_config or {}},
                                   timeout=30.0) or {}

    # ---- CLI 托管认证（第 5 类连接器）----
    # 登录命令只能跑在云端 service_harness 的沙箱里（/api/workflow/mcp-auth 那边没沙箱会直接拒），
    # 故桌面端统一代理到 /api/harness/mcp-auth/{id}/*，用云账号身份发起，前端轮询拿授权链接后自动跳转。

    async def mcp_cli_connect(self, mcp_id: int, session_id: str = "", force: bool = False) -> dict:
        """发起 CLI 托管登录：回 {mode:'CLI', stage, scanHint, authorized:false, 可能带 authUrl}。"""
        return await self._request("POST", f"/harness/mcp-auth/{int(mcp_id)}/connect",
                                   params={"session_id": session_id, "force": bool(force)},
                                   timeout=60.0)

    async def mcp_cli_poll(self, mcp_id: int, session_id: str = "") -> dict:
        """轮一次登录结果：pending 时带 authUrl/userCode/logTail，成功时 authorized=true。"""
        return await self._request("POST", f"/harness/mcp-auth/{int(mcp_id)}/poll",
                                   params={"session_id": session_id}, timeout=60.0)

    async def mcp_cli_logout(self, mcp_id: int, session_id: str = "") -> dict:
        """断开：清平台侧登记 + 在沙箱里跑厂商 CLI 的 logoutCommand。"""
        return await self._request("POST", f"/harness/mcp-auth/{int(mcp_id)}/logout",
                                   params={"session_id": session_id}, timeout=60.0)

    async def models(self) -> list[dict]:
        data = await self._request("GET", "/harness/models")
        return (data or {}).get("items") or []

    async def orch_agents(self) -> list[dict]:
        data = await self._request("GET", "/harness/orch-agents")
        return (data or {}).get("items") or []

    async def session_create(self, title: str = "云端会话") -> dict:
        return await self._request("POST", "/harness/session", json={"title": title})

    async def chat(self, body: dict) -> dict:
        return await self._request("POST", "/harness/chat", json=body)

    async def interrupt(self, turn_id: str) -> Any:
        return await self._request("POST", f"/harness/chat/{turn_id}/interrupt")

    def subscribe_url(self, turn_id: str) -> str:
        return self.base_url + f"/api/harness/chat/{turn_id}/subscribe"

    def health(self) -> dict:
        return {"baseUrl": self.base_url, "configured": bool(self.token)}
