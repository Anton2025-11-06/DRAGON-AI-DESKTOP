# -*- coding: utf-8 -*-
"""桌面端本地一轮 harness 执行器（事件→SSE 帧→SQLite 落库，与云端协议同源）。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Optional

from agentscope.event import (
    HintBlockEvent, ModelCallEndEvent, ModelCallStartEvent,
    ReplyEndEvent, ReplyStartEvent, TextBlockDeltaEvent,
    ThinkingBlockDeltaEvent, ToolCallDeltaEvent, ToolCallEndEvent,
    ToolCallStartEvent, ToolResultEndEvent, ToolResultStartEvent,
    ToolResultTextDeltaEvent, UserInterruptEvent,
)
from agentscope.message import UserMsg

from . import (computer_use, config, db, events, hitl, mcp_auth, mcp_client, models,
               orch_pipelines, orch_sync, workspace as ws_mod)
from .agent import AGENT_ID, AGENT_NAME, build_agent
from .artifacts import WorkspaceArtifactWatcher, merge_present_artifacts
from .cloud_client import CloudClient, CloudError
from .purpose import extract_purpose, with_purpose_schema
from .tools import KBSearchTool, RemoteMCPTool, _normalize_artifacts, _normalize_links

log = logging.getLogger("dragon.desktop.runner")

PRESENT_TOOLS = {"present_output", "present_link"}

# 帧字段口径抄云端 harness_trace：结果全文攒到 4000 落库，实时帧只给 400 摘要
RESULT_TEXT_MAX = 4000
RESULT_PREVIEW_MAX = 400
ERROR_MAX = 500
# MCP 工具桥：与云端 harness mcp_tools.py 同口径（每连接最多 30 个工具）
MAX_TOOLS_PER_SERVER = 30
MCP_LIST_TIMEOUT = 10.0
MCP_CALL_TIMEOUT = 120.0
# 单智能体模式下 agentscope 的 name 是技术名，界面上要看到中文标题
AGENT_DISPLAY = {AGENT_NAME: "深度探索"}

_REMINDER_TAG = re.compile(r"</?\s*system-reminder\s*>", re.I)


def _unwrap_reminder(text: Any) -> str:
    """与前端 unwrapReminder 同口径：提醒入库前剥掉 system-reminder 外壳。"""
    return _REMINDER_TAG.sub("", str(text or "")).strip()


def _mcp_sanitize_schema(schema: Any) -> dict:
    """远端工具入参 JSON Schema 兜底：保证 object + properties 是 dict（抄云端 mcp_tools）。"""
    if hasattr(schema, "model_dump"):
        schema = schema.model_dump(by_alias=True, exclude_none=True)
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    out = dict(schema)
    out.setdefault("type", "object")
    if not isinstance(out.get("properties"), dict):
        out["properties"] = {}
    return out


def _format_mcp_result(result: Any) -> str:
    """MCP 工具结果 → 文本（内容 + 资源链接 + 结构化结果；与云端 mcp_tools 同口径）。"""
    result = result if isinstance(result, dict) else {}
    content = str(result.get("content") or "")
    urls = [str(u) for u in (result.get("urls") or []) if u]
    structured = result.get("structured")
    parts: list[str] = []
    if content:
        parts.append(content)
    if urls:
        parts.append("资源链接：\n" + "\n".join(urls))
    if structured not in (None, {}, [], ""):
        try:
            parts.append("结构化结果：" + json.dumps(structured, ensure_ascii=False, default=str))
        except Exception:  # noqa: BLE001
            parts.append("结构化结果：" + str(structured))
    text = "\n\n".join(parts) if parts else "(空结果)"
    if result.get("isError"):
        raise RuntimeError(text)
    return text


class TraceCollector:
    def __init__(self, turn_id: Optional[str] = None) -> None:
        self.turn_id = turn_id
        self.seq = 0
        self.steps: list[dict] = []
        # 已 INSERT 的步骤 seq：再次 sync 走 UPDATE，避免重复行
        self._persisted: set[int] = set()
        # 自上次落库后有改动的步骤 seq：只刷脏步骤，不再全量重写
        self._dirty: set[int] = set()
        self.usage = {"inputTokens": 0, "outputTokens": 0, "modelCalls": 0,
                      "toolCalls": 0, "toolFailures": 0, "modelMs": 0, "toolMs": 0}
        self._started = time.time()

    def add(self, **kwargs) -> dict:
        self.seq += 1
        step = {"seq": self.seq, "span_id": db.new_id(), **kwargs}
        self.steps.append(step)
        # 步骤一产生就落库：运行中打开执行明细也能立刻看到
        self._dirty.add(self.seq)
        self.sync()
        return step

    def touch(self, step: Optional[dict]) -> None:
        """标记步骤有改动，等下次 sync 只刷新它（add 新建的步骤已自动登记）。"""
        if not step:
            return
        seq = step.get("seq")
        if seq is not None:
            self._dirty.add(int(seq))

    def sync(self) -> None:
        """增量落库：只写脏步骤（新步骤 INSERT、已落库步骤 UPDATE），整批一个事务。

        旧实现每次 sync 都把全部步骤逐条 UPDATE+commit，长轮次下 O(N²) 次同步写
        会把单线程事件循环拖到所有接口超时。
        """
        if not self.turn_id or not self._dirty:
            return
        inserts: list[dict] = []
        updates: list[dict] = []
        dirty_seqs: list[int] = []
        for st in self.steps:
            seq = st.get("seq")
            if seq is None:
                continue
            seq = int(seq)
            if seq not in self._dirty:
                continue
            dirty_seqs.append(seq)
            if seq in self._persisted:
                updates.append(st)
            else:
                inserts.append(st)
        if not inserts and not updates:
            self._dirty.difference_update(dirty_seqs)
            return
        db.sync_trace_steps(self.turn_id, inserts, updates)
        for st in inserts:
            seq = st.get("seq")
            if seq is not None:
                self._persisted.add(int(seq))
        self._dirty.difference_update(dirty_seqs)

    def persist(self, turn_id: str, status: str) -> dict:
        # 终态收尾：同一 turn_id 下 sync 只补齐/更新，不会重复插入
        self.turn_id = turn_id
        self.sync()
        self.usage["durationMs"] = int((time.time() - self._started) * 1000)
        self.usage["status"] = status
        return self.usage


class TurnRunner:
    def __init__(self, turn_id: str, session_id: int, payload: dict):
        self.turn_id = turn_id
        self.session_id = session_id
        self.payload = payload
        self.workspace = ws_mod.LocalWorkspace()
        self.cloud = CloudClient()
        self.artifacts: list[dict] = []
        self.links: list[dict] = []
        self.model_name: Optional[str] = None
        self.collector = TraceCollector(turn_id)
        self._trace_sync_at = 0.0
        # 帧里的 agent/agentLabel：单智能体固定 deep_explore，编排流水线由 ReplyStart 覆盖
        self.agent_key = AGENT_NAME
        self.agent_label = AGENT_DISPLAY.get(AGENT_NAME, AGENT_NAME)
        # 编排内部名（leader_1 / member_1_0 / orch_agent_1）→ 展示名，与云端 harness_trace 同口径
        self.agent_labels: dict[str, str] = {}
        # reply_id → 参与者内部名：团队并发下各成员事件交错，归属只能按 reply_id 认
        self._reply_agents: dict[str, str] = {}
        self.tool_started_at: dict[str, float] = {}
        # 模型 span 按 reply_id 存放：团队多成员并发调模型时不能共用一个格子
        self.model_spans: dict[str, dict] = {}
        self.finished_reason: str = ""
        # 主执行角色的内部名（普通对话=自身，team=队长，goal=执行者，sop=首节点执行者）：
        # 多智能体下 model_name / finished_reason 只认主角色，不能被其他参与者覆盖
        self.primary_key: Optional[str] = None
        # 本轮全部参与者的 (state, name)：轮末探测 AskUser/授权挂起（见 core/hitl.py）
        self.hitl_targets: list[tuple] = []

    async def _on_approval(self, req: dict) -> None:
        await events.publish(self.turn_id, "permission.request", req)

    def _sync_trace(self, throttle: bool = False) -> None:
        """运行中增量持久化 trace 步骤；流式增量（思考）按 1s 节流，别把 SQLite 写爆。"""
        now = time.time()
        if throttle and now - self._trace_sync_at < 1.0:
            return
        self._trace_sync_at = now
        self.collector.sync()

    def _memory_snapshot(self) -> dict[str, float]:
        """Memory/ 下每个 md 的 mtime：轮末对比，告诉链路这轮记了什么。"""
        root = Path(self.workspace.workdir) / "Memory"
        snap: dict[str, float] = {}
        try:
            for p in root.rglob("*.md"):
                try:
                    snap[str(p.relative_to(root)).replace("\\", "/")] = p.stat().st_mtime
                except OSError:
                    continue
        except OSError:
            pass
        return snap

    def _memory_changed(self, before: dict[str, float]) -> list[str]:
        after = self._memory_snapshot()
        changed = sorted(name for name, ts in after.items() if before.get(name) != ts)
        out: list[str] = []
        for name in changed:
            if name == "MEMORY.md":
                # 首次启动时 middleware 会建一个空的 MEMORY.md，不算「记了东西」
                try:
                    if (Path(self.workspace.workdir) / "Memory" / name).stat().st_size == 0:
                        continue
                except OSError:
                    continue
            out.append(name)
        return out

    async def _build_mounted(self, mounts: dict) -> tuple[list, dict]:
        mounts = mounts or {}
        kb_ids = [int(x) for x in (mounts.get("kbIds") or [])]
        mcp_ids = [int(x) for x in (mounts.get("mcpIds") or [])]
        skill_ids = [int(x) for x in (mounts.get("skillIds") or [])]
        tool_ids = [int(x) for x in (mounts.get("toolIds") or [])]
        tools: list = []
        summary: dict = {"kbNames": [], "mcpNames": [], "builtinMcpNames": [],
                         "skillNames": [], "toolNames": []}

        if kb_ids:
            names = []
            try:
                for kb in await self.cloud.knowledge_options():
                    if int(kb.get("id") or kb.get("kbId") or 0) in kb_ids:
                        names.append(kb.get("name") or kb.get("kbName") or str(kb.get("id")))
            except Exception as e:  # noqa: BLE001
                log.warning("kb options failed: {}", e)
            summary["kbNames"] = names or [str(i) for i in kb_ids]
            tools.append(KBSearchTool(self.cloud, kb_ids))

        if skill_ids:
            names = [r["name"] for r in db.query(
                "SELECT name FROM local_skills WHERE id IN (%s) AND status=1"
                % ",".join("?" for _ in skill_ids), tuple(skill_ids))]
            summary["skillNames"] = names

        if mcp_ids:
            rows = db.query("SELECT * FROM mcp_connectors WHERE id IN (%s) AND status=1"
                            % ",".join("?" for _ in mcp_ids), tuple(mcp_ids))
            used_names: set[str] = set()
            for row in rows:
                if (row.get("source") == "builtin"
                        and row.get("command") == computer_use.BUILTIN_KEY):
                    # 内置电脑操控：不走上游 MCP 协议，直接展开成本机工具组
                    summary["builtinMcpNames"].append(row["name"])
                    tools.extend(computer_use.build_tools(self.turn_id))
                    continue
                summary["mcpNames"].append(row["name"])
                prefer_cloud = self._mcp_prefer_cloud(row)
                try:
                    remote_tools = await self._mcp_remote_tools(row, prefer_cloud)
                except Exception as e:  # noqa: BLE001
                    log.warning("mcp tools list failed id=%s name=%s: %s",
                                row.get("id"), row.get("name"), e)
                    remote_tools = None
                if remote_tools:
                    # 逐工具挂载（与云端 mcp_tools.py 同命名口径）：模型直接看到每个工具
                    # 的真实入参，不必再猜通用桥里的 tool/arguments
                    slug = mcp_client.tool_slug(row.get("name"),
                                                row.get("id") or row.get("cloud_id") or "")
                    for item in remote_tools[:MAX_TOOLS_PER_SERVER]:
                        remote_name = str(item.get("name") or "").strip()
                        if not remote_name:
                            continue
                        base_name = f"mcp_{slug}_{mcp_client.sanitize_tool_name(remote_name)}"
                        tool_name = base_name
                        n = 2
                        while tool_name in used_names:
                            tool_name = f"{base_name}_{n}"
                            n += 1
                        used_names.add(tool_name)
                        schema = _mcp_sanitize_schema(item.get("inputSchema"))
                        desc = (str(item.get("description") or "").strip()
                                or f"MCP 连接「{row.get('name')}」上的工具 {remote_name}。")
                        tool = RemoteMCPTool(
                            name=tool_name, description=desc, schema=schema,
                            invoke=self._make_mcp_tool_invoke(row, remote_name, prefer_cloud),
                            strip_purpose="purpose" not in (schema.get("properties") or {}),
                        )
                        tools.append(with_purpose_schema(tool))
                    continue
                if remote_tools is None:
                    # 清单拉不到（不通/需认证）：保留通用桥，调用时报出真实错误
                    generic_name = f"mcp_{str(row.get('name') or '').replace(' ', '_')}"
                    while generic_name in used_names:
                        generic_name += "_"
                    used_names.add(generic_name)
                    tools.append(RemoteMCPTool(
                        name=generic_name,
                        description=f"MCP 连接器 {row.get('name')} 的通用调用入口",
                        schema={"type": "object", "properties": {
                            "tool": {"type": "string", "description": "远端工具名"},
                            "arguments": {"type": "object", "description": "工具入参"},
                            "purpose": {"type": "string"}},
                            "required": ["tool"]},
                        invoke=self._invoke_mcp(row, prefer_cloud),
                    ))
        if tool_ids:
            summary["toolNames"] = [str(i) for i in tool_ids]
        return tools, summary

    @staticmethod
    def _mcp_prefer_cloud(row: dict) -> bool:
        """云端持有凭证或云端沙箱执行的连接（非 NONE 认证 / STDIO）优先走云代理。"""
        if not row.get("cloud_id"):
            return False
        if mcp_auth.norm_type(row.get("type")) == mcp_auth.TYPE_STDIO:
            return True
        return mcp_auth.norm_auth(row.get("auth_type")) != mcp_auth.AUTH_NONE

    @staticmethod
    def _mcp_local_plausible(row: dict) -> bool:
        """本地直连是否有可能成功（地址/命令在本地且凭证可得）。"""
        type_ = mcp_auth.norm_type(row.get("type"))
        auth_type = mcp_auth.norm_auth(row.get("auth_type"))
        if type_ == mcp_auth.TYPE_STDIO:
            has_endpoint = bool(str(row.get("command") or "").strip())
        else:
            has_endpoint = bool(str(row.get("url") or "").strip())
        if not has_endpoint:
            return False
        if auth_type == mcp_auth.AUTH_NONE:
            return True
        if auth_type == mcp_auth.AUTH_STATIC:
            return bool(mcp_auth.local_static_values(row))
        return False

    def _mcp_attempts(self, row: dict, prefer_cloud: bool) -> list:
        """本次调用的通道顺序（云端代理 / 本地直连），每个通道只试一次。"""
        attempts: list[tuple] = []
        if row.get("cloud_id"):
            attempts.append(("cloud", row.get("cloud_id")))
        if self._mcp_local_plausible(row):
            attempts.append(("local", None))
        if not attempts:
            # 只为拿到 build_injection 的认证提示（如本地 OAUTH 连接）
            attempts.append(("local", None))
        if not prefer_cloud:
            attempts.reverse()
        return attempts

    async def _mcp_remote_tools(self, row: dict, prefer_cloud: bool) -> list:
        """拉远端工具清单：云端关联可直接代理，本地 SDK 直连兜底，全失败才报错。"""
        errors: list[str] = []
        for mode, cid in self._mcp_attempts(row, prefer_cloud):
            try:
                if mode == "cloud":
                    return await asyncio.wait_for(self.cloud.mcp_tools(int(cid)),
                                                  timeout=MCP_LIST_TIMEOUT) or []
                return await asyncio.wait_for(
                    mcp_client.list_tools(row, int(row.get("id") or 0)),
                    timeout=MCP_LIST_TIMEOUT) or []
            except Exception as e:  # noqa: BLE001
                errors.append(self._mcp_error_text(e, mode))
        raise RuntimeError("；".join(errors) or "工具清单获取失败")

    @staticmethod
    def _mcp_error_text(e: Exception, mode: str) -> str:
        if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
            return "请求超时（服务器未在时限内响应）"
        if isinstance(e, CloudError) or mode == "cloud":
            msg = str(e) or "云端调用失败"
            if isinstance(e, CloudError) and ("认证" in msg or "过期" in msg) \
                    and "连接器" not in msg:
                msg += "（请到「连接器 / MCP」页面完成该连接的认证后再试）"
            return msg
        if isinstance(e, mcp_auth.McpAuthError):
            msg = str(e)
            if e.needs_auth and "连接器" not in msg:
                msg += "（请到「连接器 / MCP」页面完成该连接的认证后再试）"
            return msg
        return mcp_client.format_error(e)

    async def _call_mcp_remote(self, row: dict, remote_name: str,
                               arguments: Optional[dict], prefer_cloud: bool) -> str:
        """按通道顺序调远端工具：成功返回结果文本，工具 isError 直接报错不换通道。"""
        attempts = self._mcp_attempts(row, prefer_cloud)
        multi = len(attempts) > 1
        errors: list[str] = []
        for mode, cid in attempts:
            try:
                if mode == "cloud":
                    result = await self.cloud.mcp_call_tool(
                        int(cid), remote_name, arguments or {})
                else:
                    result = await asyncio.wait_for(
                        mcp_client.call_tool(row, remote_name, arguments or {}),
                        timeout=MCP_CALL_TIMEOUT)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                msg = self._mcp_error_text(e, mode)
                errors.append(f"{'云端' if mode == 'cloud' else '本地'}：{msg}"
                              if multi else msg)
                continue
            return _format_mcp_result(result)
        raise RuntimeError("；".join(errors) or f"调用 MCP 工具 {remote_name} 失败")

    def _make_mcp_tool_invoke(self, row: dict, remote_name: str, prefer_cloud: bool):
        async def _invoke(tool_name: str, kwargs: dict):
            return await self._call_mcp_remote(row, remote_name, dict(kwargs or {}),
                                               prefer_cloud)
        return _invoke

    def _invoke_mcp(self, row: dict, prefer_cloud: bool = False):
        async def _call(tool_name: str, kwargs: dict):
            args = kwargs.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except ValueError:
                    raise RuntimeError("arguments 必须是 JSON 对象")
            if args is None:
                args = {}
            if not isinstance(args, dict):
                raise RuntimeError("arguments 必须是 JSON 对象")
            target = str(kwargs.get("tool") or "").strip()
            if not target:
                raise RuntimeError("缺少远端工具名（tool）")
            return await self._call_mcp_remote(row, target, args, prefer_cloud)
        return _call

    async def _handle_present(self, name: str, arguments: str) -> bool:
        if name not in PRESENT_TOOLS:
            return False
        try:
            import json
            parsed = json.loads(arguments or "{}")
        except ValueError:
            return True
        if name == "present_output":
            cleaned = _normalize_artifacts(parsed.get("files"))
            if cleaned:
                # 正式清单优先排序，但不能把轮中自动发现、用户已经看到预览的文件挤掉
                self.artifacts = merge_present_artifacts(self.artifacts, cleaned)
                await events.publish(self.turn_id, events.EVT_TURN_ARTIFACTS,
                                     {"artifacts": self.artifacts})
        elif name == "present_link":
            cleaned = _normalize_links(parsed.get("links"))
            known = {a["url"] for a in self.links}
            for item in cleaned:
                if item["url"] not in known:
                    self.links.append(item)
                    known.add(item["url"])
            if cleaned:
                await events.publish(self.turn_id, events.EVT_TURN_LINKS,
                                     {"links": self.links})
        return True

    async def _register_live_artifacts(self, paths: list[str]) -> None:
        """轮中实时发现的产出文件 → 追加进产物列表并推帧。

        对齐 WorkBuddy 的 artifact created 事件：不等轮末 present_output，
        文件写到磁盘后下一帧就出现在右侧工作台，并且用户在写入过程中就能看到内容变化
        （内容级刷新靠 /workspace/watch SSE）。
        """
        known = {a["path"] for a in self.artifacts}
        added = False
        for path in paths:
            if path in known:
                continue
            self.artifacts.append({"name": Path(path).name, "path": path,
                                   "description": "", "live": True})
            known.add(path)
            added = True
        if added:
            await events.publish(self.turn_id, events.EVT_TURN_ARTIFACTS,
                                 {"artifacts": self.artifacts})

    async def _consume(self, stream, *, text_chunks: list, thinking_chunks: list,
                       tool_calls: list, calls: dict, interrupted_flag: dict,
                       segments: list) -> None:
        """agentscope 事件 → SSE 帧。

        帧字段严格贴云端 harness_trace.model_frame / tool_result_frame：前端只有一份
        applyFrame，本地少发一个 toolCallId 或 toolLabel，工具行就永远转圈或退化成英文工具名。
        TOOL/MODEL span 在这里就地补全字段（collector 收尾才落库），回放才拿得到耗时与结果。
        同步维护有序的 segments（思考/工具/回复/提醒交错）：落库后重开会话仍能保真折叠。
        """
        pending_tool_results: dict[str, dict] = {}
        tool_steps: dict[str, dict] = {}
        tool_labels: dict[str, str] = {}
        # 一次思考按 reply_id 合成一条 span：思考是逐 delta 到达的，每帧存一条会让
        # 链路开头出现几十行「深度思考」碎片，与真实执行过程对不上
        thinking_steps: dict[str, dict] = {}
        seg_seq = 0

        def _seg_id(prefix: str) -> str:
            nonlocal seg_seq
            seg_seq += 1
            return f"{prefix}-{seg_seq}"

        def _settle_thinking() -> None:
            for seg in segments:
                if seg.get("kind") == "thinking" and seg.get("active"):
                    seg["active"] = False

        def _tool_seg(tool_call_id: str) -> Optional[dict]:
            for seg in reversed(segments):
                if seg.get("kind") == "tool" and seg.get("id") == tool_call_id:
                    return seg
            return None

        def _agent_of(reply_id: Optional[str]) -> tuple[str, str]:
            """事件归属：按 reply_id 查参与者名再映射展示名（缺 ReplyStart 时回退当前）。"""
            key = self._reply_agents.get(reply_id or "")
            if key:
                return key, (self.agent_labels.get(key) or AGENT_DISPLAY.get(key, key))
            return self.agent_key, self.agent_label

        async for evt in stream:
            if isinstance(evt, TextBlockDeltaEvent):
                text_chunks.append(evt.delta)
                delta = evt.delta or ""
                if delta:
                    last = segments[-1] if segments else None
                    if last and last.get("kind") == "text":
                        last["text"] = str(last.get("text") or "") + delta
                    else:
                        _settle_thinking()
                        segments.append({"id": _seg_id("tx"), "kind": "text",
                                         "text": delta})
                await events.publish(self.turn_id, events.EVT_TEXT_DELTA,
                                     {"content": evt.delta})
            elif isinstance(evt, ThinkingBlockDeltaEvent):
                thinking_chunks.append(evt.delta)
                delta = evt.delta or ""
                if delta:
                    last = segments[-1] if segments else None
                    if last and last.get("kind") == "thinking":
                        last["text"] = str(last.get("text") or "") + delta
                        last["active"] = True
                    else:
                        _settle_thinking()
                        segments.append({"id": _seg_id("th"), "kind": "thinking",
                                         "text": delta, "active": True})
                await events.publish(self.turn_id, events.EVT_THINKING_DELTA,
                                     {"content": evt.delta})
                agent_key, agent_label = _agent_of(evt.reply_id)
                key = f"{evt.reply_id}|{agent_key}"
                step = thinking_steps.get(key)
                if step is None:
                    step = self.collector.add(kind="THINKING", thinking=evt.delta,
                                              reply_id=evt.reply_id,
                                              agent=agent_key,
                                              agent_label=agent_label)
                    thinking_steps[key] = step
                else:
                    step["thinking"] = str(step.get("thinking") or "") + (evt.delta or "")
                    self.collector.touch(step)
                self._sync_trace(throttle=True)
            elif isinstance(evt, ToolCallStartEvent):
                calls[evt.tool_call_id] = [evt.tool_call_name, []]
                # present_output / present_link 是声明性调用，不执行任何东西、前端时间线
                # 也不显示它们；存成 TOOL span 只会在链路开头/结尾留下几条假工具记录
                if evt.tool_call_name in PRESENT_TOOLS:
                    continue
                _settle_thinking()
                segments.append({"id": evt.tool_call_id, "kind": "tool",
                                 "tool": evt.tool_call_name, "arguments": "",
                                 "done": False})
                agent_key, agent_label = _agent_of(evt.reply_id)
                step = self.collector.add(kind="TOOL", tool=evt.tool_call_name,
                                          span_id=evt.tool_call_id, reply_id=evt.reply_id,
                                          agent=agent_key, agent_label=agent_label,
                                          started_at=db.now())
                tool_steps[evt.tool_call_id] = step
                self.tool_started_at[evt.tool_call_id] = time.time()
                if evt.tool_call_name not in PRESENT_TOOLS:
                    await events.publish(self.turn_id, events.EVT_TOOL_STARTED,
                                         {"tool": evt.tool_call_name,
                                          "toolCallId": evt.tool_call_id})
            elif isinstance(evt, ToolCallDeltaEvent):
                calls.setdefault(evt.tool_call_id, ["", []])[1].append(evt.delta)
            elif isinstance(evt, ToolCallEndEvent):
                name, chunks = calls.pop(evt.tool_call_id, ["", []])
                arguments = "".join(chunks)
                purpose = extract_purpose(name, arguments)
                if await self._handle_present(name, arguments):
                    if name == "present_link" and self.links:
                        link_seg = next((s for s in segments
                                         if s.get("kind") == "link"), None)
                        if link_seg is None:
                            segments.append({"id": _seg_id("lk"), "kind": "link",
                                             "links": list(self.links)})
                        else:
                            link_seg["links"] = list(self.links)
                    continue
                tool_seg = _tool_seg(evt.tool_call_id)
                if tool_seg is not None:
                    tool_seg["arguments"] = arguments
                    if purpose:
                        tool_seg["purpose"] = purpose
                trace = {"tool": name, "toolCallId": evt.tool_call_id,
                         "arguments": arguments}
                if purpose:
                    trace["purpose"] = purpose
                tool_calls.append(trace)
                tool_labels[evt.tool_call_id] = purpose or name
                step = tool_steps.get(evt.tool_call_id)
                if step is not None:
                    step["arguments"] = arguments[:RESULT_TEXT_MAX]
                    step["tool_label"] = (purpose or name)[:120]
                    self.collector.touch(step)
                    self._sync_trace()
                payload = dict(trace)
                await events.publish(self.turn_id, events.EVT_TOOL_COMPLETED, payload)
                self.collector.usage["toolCalls"] += 1
            elif isinstance(evt, HintBlockEvent):
                source = str(getattr(evt, "source", "") or "")
                meta = getattr(evt, "metadata", None) or {}
                if meta.get("guidance"):
                    # 会话引导：排队消息已作为 <system-reminder> 注入模型上下文
                    await events.publish(self.turn_id, events.EVT_TURN_NUDGE, {
                        "text": getattr(evt, "hint", ""), "guidance": True,
                        "queueId": meta.get("queueId"),
                        "source": "Session Guidance"})
                    segments.append({"id": _seg_id("nd"), "kind": "nudge",
                                     "text": _unwrap_reminder(getattr(evt, "hint", ""))})
                elif "Autonomy Guard" in source or "Tool Recovery" in source:
                    await events.publish(self.turn_id, events.EVT_TURN_NUDGE, {
                        "text": getattr(evt, "hint", ""),
                        "nudge": meta.get("nudge"), "maxNudges": meta.get("max_nudges"),
                        "unfinished": meta.get("unfinished")})
                    segments.append({"id": _seg_id("nd"), "kind": "nudge",
                                     "text": _unwrap_reminder(getattr(evt, "hint", "")),
                                     "nudge": meta.get("nudge"),
                                     "maxNudges": meta.get("max_nudges"),
                                     "unfinished": meta.get("unfinished")})
            elif isinstance(evt, ReplyStartEvent):
                key = str(getattr(evt, "name", None) or self.agent_key)
                self._reply_agents[evt.reply_id] = key
                self.agent_key = key
                self.agent_label = self.agent_labels.get(key) or AGENT_DISPLAY.get(key, key)
                self.collector.add(kind="AGENT", agent=key, agent_label=self.agent_label,
                                   reply_id=evt.reply_id)
            elif isinstance(evt, ModelCallStartEvent):
                agent_key, agent_label = _agent_of(evt.reply_id)
                model_name = getattr(evt, "model_name", None) or self.model_name
                step = self.collector.add(kind="MODEL", model_name=model_name,
                                          reply_id=evt.reply_id, started_at=db.now(),
                                          agent=agent_key, agent_label=agent_label)
                step["_t0"] = time.time()
                step["iteration"] = self.collector.usage["modelCalls"] + 1
                self.collector.touch(step)
                self._sync_trace()
                self.model_spans[evt.reply_id] = step
            elif isinstance(evt, ModelCallEndEvent):
                self.collector.usage["inputTokens"] += int(evt.input_tokens or 0)
                self.collector.usage["outputTokens"] += int(evt.output_tokens or 0)
                self.collector.usage["modelCalls"] += 1
                step = self.model_spans.pop(evt.reply_id, None) or {}
                t0 = step.pop("_t0", None) or time.time()
                ms = int((time.time() - t0) * 1000)
                step["input_tokens"] = int(evt.input_tokens or 0)
                step["output_tokens"] = int(evt.output_tokens or 0)
                step["duration_ms"] = ms
                step["finished_at"] = db.now()
                step["model_name"] = getattr(evt, "model_name", None) or step.get("model_name")
                self.collector.touch(step)
                self._sync_trace()
                end_key, end_label = _agent_of(evt.reply_id)
                await events.publish(self.turn_id, events.EVT_MODEL_COMPLETED, {
                    "spanId": step.get("span_id"), "replyId": evt.reply_id,
                    "agent": step.get("agent") or end_key,
                    "agentLabel": step.get("agent_label") or end_label,
                    "iteration": step.get("iteration") or self.collector.usage["modelCalls"],
                    "modelName": step["model_name"],
                    "inputTokens": evt.input_tokens, "outputTokens": evt.output_tokens,
                    "durationMs": ms, "error": None,
                    "usage": dict(self.collector.usage)})
            elif isinstance(evt, ToolResultStartEvent):
                pending_tool_results[evt.tool_call_id] = {
                    "tool": getattr(evt, "tool_call_name", ""),
                    "reply_id": evt.reply_id,
                    "started": self.tool_started_at.get(evt.tool_call_id) or time.time(),
                }
            elif isinstance(evt, ToolResultTextDeltaEvent):
                rec = pending_tool_results.setdefault(evt.tool_call_id, {"text": ""})
                rec["text"] = str(rec.get("text") or "") + str(evt.delta or "")
            elif isinstance(evt, ToolResultEndEvent):
                rec = pending_tool_results.pop(evt.tool_call_id, {})
                state = str(getattr(evt, "state", "") or "success")
                failed = state.lower() in ("error", "failed")
                if failed:
                    self.collector.usage["toolFailures"] += 1
                started = (rec.get("started") or self.tool_started_at.get(evt.tool_call_id)
                           or time.time())
                ms = int((time.time() - started) * 1000)
                # toolMs 是「工具段总耗时」，成功失败都要计（云端 span 收口时统一累加）
                self.collector.usage["toolMs"] += ms
                full_text = str(rec.get("text") or "")
                tool_name = rec.get("tool") or (tool_steps.get(evt.tool_call_id) or {}).get("tool")
                label = tool_labels.get(evt.tool_call_id) or tool_name or ""
                step = tool_steps.get(evt.tool_call_id)
                if step is not None:
                    step["tool"] = step.get("tool") or tool_name
                    step["tool_label"] = step.get("tool_label") or label[:120]
                    step["state"] = state
                    step["result_text"] = full_text[:RESULT_TEXT_MAX]
                    step["duration_ms"] = ms
                    step["finished_at"] = db.now()
                    if failed:
                        step["error"] = full_text[:ERROR_MAX]
                    self.collector.touch(step)
                    self._sync_trace()
                self.tool_started_at.pop(evt.tool_call_id, None)
                meta = getattr(evt, "metadata", None) or {}
                hits = meta.get("results") if isinstance(meta, dict) else None
                source_count = len(hits) if isinstance(hits, list) else 0
                agent_key, agent_label = _agent_of(evt.reply_id)
                frame = {
                    "toolCallId": evt.tool_call_id, "spanId": evt.tool_call_id,
                    "tool": tool_name, "toolLabel": label,
                    "state": state, "durationMs": ms,
                    "resultPreview": full_text[:RESULT_PREVIEW_MAX],
                    "truncated": len(full_text) > RESULT_TEXT_MAX,
                    "sourceCount": source_count,
                    "agent": agent_key, "agentLabel": agent_label,
                }
                if failed:
                    frame["error"] = full_text[:ERROR_MAX]
                tool_seg = _tool_seg(evt.tool_call_id)
                if tool_seg is not None:
                    tool_seg["state"] = state
                    tool_seg["durationMs"] = ms
                    tool_seg["resultPreview"] = full_text[:RESULT_PREVIEW_MAX]
                    tool_seg["done"] = True
                await events.publish(self.turn_id, events.EVT_TOOL_RESULT_COMPLETED, frame)
            elif isinstance(evt, ReplyEndEvent):
                # 收尾原因进汇总，不占一条链路步骤：曾经它是无 kind 的工具行。
                # 多智能体下只认主执行角色的 ReplyEnd（成员/检查者结束不代表本轮）
                key = self._reply_agents.get(getattr(evt, "reply_id", None) or "")
                if self.primary_key is None or key is None or key == self.primary_key:
                    self.finished_reason = str(getattr(evt, "finished_reason", "") or "")

    async def _run_with_stop_watch(self, coro_factory):
        task = asyncio.create_task(coro_factory())
        while not task.done():
            row = db.turn_row(self.turn_id)
            if row and row["status"] == db.TURN_INTERRUPTING:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                return True
            done, _ = await asyncio.wait({task}, timeout=0.35)
            if done:
                break
        return await task

    async def run(self) -> None:
        await events.publish(self.turn_id, events.EVT_TURN_STARTED, {})
        text_chunks: list[str] = []
        thinking_chunks: list[str] = []
        tool_calls: list[dict] = []
        segments: list[dict] = []
        calls: dict = {}
        status = db.TURN_COMPLETED
        error: Optional[str] = None
        interrupted = False
        orch_mode = str(self.payload.get("orchMode") or "single")
        state_specs: list[tuple] = []
        built: Optional[dict] = None
        agent: Any = None
        permission_mode = db.get_setting("permissionMode", config.PERMISSION_BYPASS)
        # 轮初快照：轮末对比 Memory/ 的 mtime，写入长期记忆的事实要能被看见
        mem_before = self._memory_snapshot()
        # 轮内产出文件监视：构造时拷工作区基线，之后每 350ms 扫新建/改写的文件
        watcher: Optional[WorkspaceArtifactWatcher] = None

        try:
            # 构造时要拷一遍工作区基线（扫盘）：丢到线程池，别卡住事件循环
            watcher = await asyncio.to_thread(WorkspaceArtifactWatcher,
                                              self.workspace.workdir)
            watcher.start(self._register_live_artifacts)
            payload = self.payload
            mounts = payload.get("mounts") or {}
            orch_mode = str(payload.get("orchMode") or "single")
            orch_config_id = int(payload.get("orchConfigId") or 0)
            selected_model = int(payload.get("modelId") or 0)

            user_text = payload.get("message") or ""
            attachments = payload.get("attachments") or []
            if attachments:
                lines = ["\n【本轮附件（已在工作区中）】"]
                for a in attachments:
                    lines.append(f"- {a.get('name')}: {a.get('path')}")
                user_text += "\n".join(lines)
            inputs = UserMsg(name="user", content=user_text)

            # 编排配置按 mode 查：同一数值可能是别的模式的本地 id 或 cloud_id，
            # 不按模式匹配会把别的智能体的配置套到当前模式上
            cfg: Optional[dict] = None
            cfg_id = 0
            cfg_name = ""
            if orch_config_id:
                row = db.query_one(
                    "SELECT * FROM orch_configs WHERE id=? AND mode=?",
                    (orch_config_id, orch_mode))
                if not row:
                    row = db.query_one(
                        "SELECT * FROM orch_configs WHERE cloud_id=? AND mode=? "
                        "ORDER BY id LIMIT 1", (orch_config_id, orch_mode))
                if not row:
                    raise ValueError("编排智能体配置不存在或已删除" if orch_mode == "single"
                                     else "编排配置不存在或已删除")
                # 统一用本地自增 id 作 cid：本地行 id 与云端 cloud_id 是两套序列，
                # 混用会让本地 id=1 与云端行 cloud_id=1 撞 state 键；sync-cloud 回填
                # cloud_id 后 cid 还会漂移，已有 state 断档成孤儿
                cfg_id = int(row["id"])
                cfg_name = str(row["name"] or "")
                cfg = {**db.jload(row["config_json"], {}), "id": cfg_id}
                # 兜底自愈：历史摘要行（team 无 members / leader 等）无法实例化，
                # 执行前按 cloud_id 拉一次 detail 补全并回写；拉不到则保留原配置，
                # 由 orch_pipelines.plan 报出明确的业务错误
                if row.get("cloud_id") and orch_sync.is_summary_only(orch_mode, cfg):
                    detail = await orch_sync.fetch_detail(orch_mode, int(row["cloud_id"]))
                    if detail:
                        cfg = {**orch_sync.save_detail(row, orch_mode, detail), "id": cfg_id}
                cfg["systemPrompt"] = cfg.get("systemPrompt") or cfg.get("system_prompt")
                cfg["mounts"] = cfg.get("mounts") or {}
                # 页面勾选的四类能力 + 手选模型只覆盖本轮执行角色（云端 orch_runtime 同口径）
                self._apply_runtime_overrides(cfg, orch_mode, mounts, selected_model)

            async def model_builder(mid: int):
                # 不回退到页面手选的 selected_model：页面模型只覆盖本轮执行角色，
                # 非执行角色（团队成员/SOP 后续节点）未配模型时落到默认模型，
                # 否则页面模型会静默泄漏给它们
                real_id = int(mid or models.default_model_id() or 0)
                mdl, name = models.build_model(real_id)
                return mdl, name

            if cfg and orch_mode in ("team", "goal", "sop"):
                # 多智能体：实例化 TeamPipeline / GoalPipeline / SOPEngine 真实执行。
                # state 口径（与云端 orch_pipelines 同源）：team 每个成员各自独立
                # state（leader=…_leader/sid，成员=…_member/sid:index）；goal / sop
                # 共用一份 state（state_group="shared"），见 orch_pipelines.plan。
                plan_result = orch_pipelines.plan(orch_mode, cfg, self.session_id)
                self.agent_labels = {
                    p["agent_name"]: p["label"] for p in plan_result["participants"]
                    if p.get("agent_name") and p.get("label")}
                primary = next((p for p in plan_result["participants"]
                                if p["id"] == plan_result["primary_id"]),
                               plan_result["participants"][0])
                self.agent_key = primary["agent_name"]
                self.primary_key = self.agent_key
                self.agent_label = (self.agent_labels.get(self.agent_key)
                                    or AGENT_DISPLAY.get(self.agent_key, self.agent_key))
                mounted_map = {}
                for p in plan_result["participants"]:
                    tools, summary = await self._build_mounted(p["mounts"] or {})
                    mounted_map[p["id"]] = {"tools": tools, "summary": summary}
                built = await orch_pipelines.build_pipeline_stream(
                    plan_result, user_key="local", workspace=self.workspace,
                    mounted_map=mounted_map,
                    model_builder=model_builder,
                    agent_builder=lambda state, ws, mdl, **kw: build_agent(
                        state, ws, mdl, **kw),
                    permission_mode=permission_mode,
                    turn_id=self.turn_id, on_approval=self._on_approval,
                )
                state_specs = built["persist"]
                # 轮级模型名以主执行角色为准，不能被最后构建的参与者覆盖
                self.model_name = (built.get("model_names") or {}).get(
                    plan_result["primary_id"]) or None
                agents_list = list(built["agents"].values())
                self.hitl_targets = [(a.state, a.name) for a in agents_list]
                pipeline = built["pipeline"]
                if orch_mode == "team":
                    # team 有原生跨轮 HITL 路由：成员/队长挂着面向用户的待答时，
                    # 把用户答复转成恢复事件交给 TeamPipeline，按 reply_id 路由回
                    # 挂起者并续跑成员→队长汇总
                    parked = self._user_facing_parked(agents_list)
                    resume = None
                    if parked is not None:
                        try:
                            resume = hitl.resume_inputs(
                                parked, str(payload.get("message") or ""))
                        except Exception:  # noqa: BLE001
                            log.exception("hitl resume failed: %s", self.turn_id)
                    if resume is not None:
                        stream = pipeline.reply_stream(resume)
                    else:
                        # 只有内部调度挂起（如队长 TeamAssign）或恢复事件构造失败：
                        # 先逐个闭合残留挂起再当新一轮输入，避免撞 _check_incoming_event
                        await self._close_parked_agents(agents_list)
                        stream = pipeline.reply_stream(inputs)
                else:
                    # goal/sop 共享同一 AgentState（reply_id 单槽），pipeline 的跨轮
                    # reply_id 路由不可靠：先逐个参与者闭合残留挂起，再按新消息开新一轮
                    await self._close_parked_agents(agents_list)
                    stream = pipeline.reply_stream(inputs)
            else:
                if cfg and orch_mode == "single":
                    # 单智能体编排：用配置自己的提示词/挂载/模型建独立智能体
                    # （state 键 orch_single_{cid}，不污染普通对话的 harness_agent）
                    merged = cfg.get("mounts") or {}
                    mid = int(merged.get("modelId") or 0)
                    if not mid:
                        raise ValueError(
                            "该单智能体未配置模型：请在本页选择模型，或到单智能体页面配好模型")
                    mounted_tools, mount_summary = await self._build_mounted(merged)
                    mdl, self.model_name = await model_builder(mid)
                    state = orch_pipelines.load_state(
                        "local", f"orch_single_{cfg_id}", str(self.session_id))
                    agent = await build_agent(
                        state, self.workspace, mdl, mounted_tools=mounted_tools,
                        mount_summary=mount_summary,
                        system_prompt=cfg.get("systemPrompt"),
                        agent_name=f"orch_agent_{cfg_id}",
                        turn_id=self.turn_id, on_approval=self._on_approval,
                        permission_mode=permission_mode,
                    )
                    self.agent_key = agent.name
                    self.agent_label = (cfg_name or str(cfg.get("name") or "").strip()
                                        or agent.name)
                    self.agent_labels = {agent.name: self.agent_label}
                    state_specs = [(f"orch_single_{cfg_id}", str(self.session_id), state)]
                else:
                    mounted_tools, mount_summary = await self._build_mounted(mounts)
                    mdl, self.model_name = await model_builder(selected_model)
                    state = orch_pipelines.load_state("local", AGENT_ID,
                                                      str(self.session_id))
                    agent = await build_agent(
                        state, self.workspace, mdl, mounted_tools=mounted_tools,
                        mount_summary=mount_summary, system_prompt=None,
                        turn_id=self.turn_id, on_approval=self._on_approval,
                        permission_mode=permission_mode,
                    )
                    self.agent_key = agent.name
                    self.agent_label = AGENT_DISPLAY.get(agent.name, agent.name)
                    self.agent_labels = {agent.name: self.agent_label}
                    state_specs = [(AGENT_ID, str(self.session_id), agent.state)]
                self.primary_key = agent.name
                self.hitl_targets = [(agent.state, agent.name)]
                # 上轮挂起待答（AskUser / 授权确认）→ 本轮消息转成恢复事件回灌，
                # 智能体从挂起点继续；没有挂起就是普通 UserMsg。
                resume = None
                try:
                    resume = hitl.resume_inputs(agent, str(payload.get("message") or ""))
                except Exception:  # noqa: BLE001  恢复事件构造失败不能让整轮起不来
                    log.exception("hitl resume failed: %s", self.turn_id)
                stream = agent.reply_stream(resume if resume is not None else inputs)

            async def _consume_task():
                await self._consume(stream, text_chunks=text_chunks,
                                    thinking_chunks=thinking_chunks,
                                    tool_calls=tool_calls, calls=calls,
                                    interrupted_flag={}, segments=segments)

            interrupted = await self._run_with_stop_watch(_consume_task)
            if hasattr(stream, "aclose"):
                try:
                    await stream.aclose()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    pass
            if not interrupted:
                # 停监视 0.35s 轮询间隙内本轮恰好跑完，但用户已在这之前点了停止/按了 ESC：
                # 行状态已是 INTERRUPTING，仍按中断收口，不能把被取消的轮次标成正常完成
                row_now = db.turn_row(self.turn_id)
                if row_now and row_now.get("status") == db.TURN_INTERRUPTING:
                    interrupted = True
            if interrupted:
                status = db.TURN_INTERRUPTED
                error = "本轮已中断"
                await self._close_interrupted(built, agent)
        except asyncio.CancelledError:
            status = db.TURN_INTERRUPTED
            error = "本轮已中断"
            interrupted = True
        except Exception as e:  # noqa: BLE001
            log.exception("turn failed: %s", self.turn_id)
            status = db.TURN_FAILED
            error = str(e)
        finally:
            # 电脑操控状态收尾：无论正常结束/中断/异常，都要撤掉屏幕顶部「正在操作」提示
            computer_use.end_control(self.turn_id)
            # 最新停监视：已经在写出的文件此刻还可能要推 turn.artifacts，
            # 先停掉才能保证终态帧之后不再有产物帧冒出
            if watcher is not None:
                await watcher.stop()
            for aid, skey, st in state_specs:
                orch_pipelines.persist_state("local", aid, skey, st)
            # 轮末 HITL 探测：本轮正常跑完但 state 里还挂着待答的工具调用（AskUser 这类
            # is_external_tool 把执行权交回外部后就 return）→ 判「等待答复」而非成功。
            # 否则下一轮塞的是普通 UserMsg，agentscope 等不到那个调用的结果，
            # 会话从这一条起再也发不动（与云端 run_harness_turn 的 probe 同口径）。
            hitl_frame: dict = {}
            if status == db.TURN_COMPLETED and not interrupted:
                # 流水线可能有多个参与者（团队各成员各自 state，目标/SOP 共享 state），
                # 逐个探测并优先面向用户的挂起：成员 AskUser 时队长同时停在内部
                # TeamAssign 挂起上，不能把派活 prompt 当问题抛给用户
                hitl_frame = hitl.probe_pending(self.hitl_targets)
                if hitl_frame:
                    status = db.TURN_INTERRUPTED
                    # 仅单智能体/团队支持跨轮续答；goal/sop 下一轮会先闭合残留挂起
                    # 再开新一轮，前端据此不要把答复标成「回答后自动继续」
                    hitl_frame["resumable"] = orch_mode in ("single", "team")
                    question = str(hitl_frame.get("question") or "")
                    error = (f"智能体正在等待你的答复：{question}" if question
                             else "智能体正在等待你的答复")
            summary = self.collector.persist(self.turn_id, status)
            if self.finished_reason:
                # 收尾原因（completed / max_iters / …）只进汇总，不再伪装成一条链路步骤
                summary = {**(summary or {}), "finishedReason": self.finished_reason}
            if hitl_frame:
                # 问题随 trace_summary 落库：重开会话时历史行也能还原答题表单
                # （resumable=False 是有效值，不能按 truthy 过滤掉）
                summary = {**(summary or {}),
                           **{k: v for k, v in hitl_frame.items()
                              if v is not None and v != "" and v != []}}
            memory_files = self._memory_changed(mem_before)
            if memory_files:
                # 长期记忆写入落进 trace_summary：链路抽屉里能看到这轮记了哪几条
                summary = {**(summary or {}), "memoryFiles": memory_files}
            if summary:
                await events.publish(self.turn_id, events.EVT_TURN_USAGE,
                                     {"summary": summary})
            content = "".join(text_chunks)
            thinking = "".join(thinking_chunks) or None
            # 收口前落定仍在进行的思考段：历史回放不会再收到终态帧替它收尾
            for seg in segments:
                if seg.get("kind") == "thinking" and seg.get("active"):
                    seg["active"] = False
            db.finish_turn(self.turn_id, status=status, content=content,
                           thinking=thinking, tool_calls=tool_calls,
                           artifacts=self.artifacts, error=error,
                           model_name=self.model_name, trace_summary=summary,
                           segments=segments)
            if status == db.TURN_COMPLETED:
                await events.publish(self.turn_id, events.EVT_TURN_COMPLETED,
                                     {"content": content})
            elif status == db.TURN_INTERRUPTED:
                frame = {"reason": error, "content": content}
                frame.update(hitl_frame)
                await events.publish(self.turn_id, events.EVT_TURN_INTERRUPTED, frame)
            else:
                await events.publish(self.turn_id, events.EVT_TURN_FAILED,
                                     {"error": error})
            # 连续发送队列：本轮终态后自动取下一条排队消息执行
            try:
                from . import queue as queue_mod
                # AskUser 挂起：本轮消息已消费，队列停在「等你作答」，不能自动发下一条
                await queue_mod.on_turn_finished(self.turn_id, status,
                                                 waiting=bool(hitl_frame))
            except Exception:  # noqa: BLE001
                log.exception("queue pump failed: %s", self.turn_id)

    async def _close_interrupted(self, built: Optional[dict], agent: Any) -> None:
        """用 UserInterruptEvent 逐个闭合被打断的挂起调用（与云端 harness_pipeline 同口径）。

        只有挂起（等 AskUser/授权/外部执行）的回复才需要闭合；goal/sop 的参与者
        共享同一 AgentState（reply_id 单槽），不能走 pipeline 的 reply_id 路由，
        逐个参与者直接发事件才能把 verifier / 非首节点的挂起也闭合。
        """
        await self._close_parked_agents(self._participants(built, agent))

    @staticmethod
    def _participants(built: Optional[dict], agent: Any) -> list:
        if built and built.get("agents"):
            return list(built["agents"].values())
        return [agent] if agent is not None else []

    @staticmethod
    def _user_facing_parked(agents: list) -> Any:
        """找一个仍挂着面向用户待答调用的参与者（跳过 TeamAssign 等内部调度）。"""
        for a in agents:
            state = getattr(a, "state", None)
            if state is None:
                continue
            awaiting = hitl.awaiting_calls(state, a.name)
            if awaiting and hitl.is_user_facing(awaiting):
                return a
        return None

    async def _close_parked_agents(self, agents: list) -> None:
        """逐个参与者用 UserInterruptEvent 闭合挂起的待答调用。

        goal/sop 共享同一个 AgentState（reply_id 单槽），pipeline 的 reply_id 路由
        只会把中断派给 executor；改为遍历参与者捞出真正挂着调用的 agent 直接闭合，
        确保 pending tool_call 都补上 INTERRUPTED 结果（下次模型请求不会 400）。
        """
        for a in agents:
            state = getattr(a, "state", None)
            if state is None:
                continue
            try:
                if not hitl.awaiting_calls(state, a.name):
                    continue
                rid = getattr(state, "reply_id", None)
                if not rid:
                    continue
                async for _ in a.reply_stream(UserInterruptEvent(reply_id=rid)):
                    pass
            except Exception:  # noqa: BLE001  闭合失败只降级为未闭合
                log.exception("interrupt close failed: %s", self.turn_id)

    @staticmethod
    def _merge_mounts(base: dict, extra: dict, model_id: int = 0) -> dict:
        """两份挂载快照取并集（与云端 orch_runtime.merge_mounts 同口径）：
        四类能力 id 去重并集；modelId 优先页面手选，其次角色自带。"""
        base = base or {}
        extra = extra or {}
        out: dict = {}
        chosen = int(model_id or 0) or int(base.get("modelId") or 0)
        if chosen:
            out["modelId"] = chosen
        for key in ("kbIds", "mcpIds", "toolIds", "skillIds"):
            ids: list = []
            for src in (base, extra):
                for item in src.get(key) or []:
                    if item not in ids:
                        ids.append(item)
            out[key] = ids
        return out

    def _apply_runtime_overrides(self, cfg: dict, mode: str, extra: dict,
                                 model_id: int) -> None:
        """页面本轮勾选的四类能力与手选模型 → 只作用于「本轮执行角色」。

        口径同云端 orch_runtime.merge_extra_mounts / apply_model_override：
        single=自身、team=队长、goal=执行者+检查者、sop=第一个节点的执行者+检查者；
        其余成员/后续节点保留各自配置的挂载与模型。
        """
        if not extra and not model_id:
            return
        for role in self._exec_roles(cfg, mode):
            role["mounts"] = self._merge_mounts(role.get("mounts"), extra, model_id)

    @staticmethod
    def _exec_roles(cfg: dict, mode: str) -> list[dict]:
        if mode == "team":
            return [r for r in [cfg.get("leader")] if isinstance(r, dict)]
        if mode == "goal":
            return [r for r in [cfg.get("executor"), cfg.get("verifier")] if isinstance(r, dict)]
        if mode == "sop":
            steps = cfg.get("steps") or []
            first = steps[0] if steps else {}
            return [r for r in [first.get("executor"), first.get("verifier")]
                    if isinstance(r, dict)]
        return [cfg]


async def run_turn_async(turn_id: str, session_id: int, payload: dict) -> None:
    await TurnRunner(turn_id, session_id, payload).run()
