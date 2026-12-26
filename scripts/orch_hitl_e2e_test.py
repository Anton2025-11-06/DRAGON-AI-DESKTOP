# -*- coding: utf-8 -*-
"""多智能体编排 HITL 挂起/续答 + 收尾边界的 E2E 回归（P0 1-3 / P1 4-6 / P2 7-9）。

用一个按系统提示词标记分流的确定性假模型驱动真实 FastAPI sidecar + agentscope
流水线（不访问外部 API），覆盖：
A. team 成员 AskUser 挂起：轮末探测优先面向用户的问题（不把队长 TeamAssign
   派活 prompt 抛给用户）；下一轮答复走 TeamPipeline 原生 reply_id 路由续跑
   成员→队长汇总；frame / DB / 回放都带 resumable=True。
B. goal 检查者 AskUser 挂起：resumable=False；_close_interrupted 逐个参与者
   闭合共享 state 上的挂起（不走 pipeline 单槽路由）；下一轮先清理残留挂起
   再以新消息开启新一轮。
C. GoalPipeline verifier_reset_context=False：验证失败重试时上下文保留。
D. model_builder 不再回退页面 selected_model（成员未配模型落默认模型）；轮级
   model_name / finished_reason 只认主执行角色。
E. cfg_id 统一用本地自增 id（cloud_id 撞键 / 回填漂移不再污染 state 键）。
F. 云端拉取编排配置把 status 写入 status 列（停用配置不出现、重拉能恢复）。
G. team 成员 index 缺失/重复时自动补齐，agent_name / session_key 唯一。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runtime"))
os.environ["DRAGON_USER_DATA"] = str(ROOT / "user-data-orch-e2e")

from pydantic import BaseModel, SecretStr  # noqa: E402
from agentscope.credential import OpenAICredential  # noqa: E402
from agentscope.event import ReplyEndEvent, ReplyStartEvent  # noqa: E402
from agentscope.message import TextBlock, ToolCallBlock, ToolResultState  # noqa: E402
from agentscope.model import ChatResponse, ChatModelBase  # noqa: E402
from agentscope.model._base import FinishedReason  # noqa: E402
from agentscope.state import AgentState  # noqa: E402
from agentscope.types import ReplyFinishedReason  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from core import db, events, hitl, models, orch_pipelines  # noqa: E402
from core.agent import build_agent  # noqa: E402
from core.runner import TurnRunner  # noqa: E402
from core.workspace import LocalWorkspace  # noqa: E402
from main import app  # noqa: E402
from routers import catalog as catalog_router  # noqa: E402


def blob_of(messages) -> str:
    """把发给模型的消息列表转成可检索文本（Msg 是 pydantic 模型，按 JSON 序列化）。"""
    parts: list[str] = []
    for msg in messages or []:
        if isinstance(msg, dict):
            parts.append(json.dumps(msg, ensure_ascii=False, default=str))
            continue
        dump = getattr(msg, "model_dump", None)
        if callable(dump):
            try:
                parts.append(json.dumps(dump(mode="json"), ensure_ascii=False, default=str))
                continue
            except TypeError:
                parts.append(json.dumps(dump(), ensure_ascii=False, default=str))
                continue
        parts.append(str(msg))
    return "\n".join(parts)


class EmptyParams(BaseModel):
    pass


class DispatchModel(ChatModelBase):
    """按 handler 返回确定性 ChatResponse 的假模型，记录每次请求完整消息。"""

    def __init__(self) -> None:
        super().__init__(
            credential=OpenAICredential(api_key=SecretStr("sk-orch-e2e"),
                                        base_url="http://127.0.0.1"),
            model="fake-orch-e2e", parameters=EmptyParams(), stream=False,
        )
        self.formatter = type("FakeFormatter", (), {"supported_input_media_types": []})()
        self.calls: list[str] = []
        self.handler = None

    async def _call_api(self, model, messages, tools=None, tool_choice=None, **kwargs):
        blob = blob_of(messages)
        self.calls.append(blob)
        assert self.handler is not None, "test handler not installed"
        return self.handler(blob, tools)


def text_resp(text: str) -> ChatResponse:
    return ChatResponse(content=[TextBlock(text=text)], is_last=True,
                        finished_reason=FinishedReason.COMPLETED)


def tool_resp(call_id: str, name: str, payload: dict) -> ChatResponse:
    return ChatResponse(
        content=[ToolCallBlock(id=call_id, name=name,
                               input=json.dumps(payload, ensure_ascii=False))],
        is_last=True, finished_reason=FinishedReason.COMPLETED,
    )


def ask_user_payload(question: str, header: str, labels: list[str]) -> dict:
    options = [{"label": label, "description": f"{label}说明"} for label in labels]
    return {"questions": [{"question": question, "header": header,
                           "options": options, "multi_select": False}]}


def frames_of(c, turn_id: str) -> list[dict]:
    return c.get(f"/chat/{turn_id}/frames").json().get("data") or []


def terminal_frame(c, turn_id: str, ftype: str) -> dict:
    for f in frames_of(c, turn_id):
        if f.get("type") == ftype:
            return f
    return {}


def wait_turn(c, turn_id: str, timeout: float = 30.0) -> dict:
    """等轮次进入终态，并等终态帧落到事件缓冲（帧在 finish_turn 之后才发）。"""
    end = time.time() + timeout
    while time.time() < end:
        row = db.turn_row(turn_id)
        if row and row["status"] in db.TERMINAL_STATUSES:
            break
        time.sleep(0.1)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if any(f.get("type") in events.TERMINAL_EVENT_TYPES
               for f in frames_of(c, turn_id)):
            break
        time.sleep(0.05)
    return db.turn_row(turn_id) or {}


def wait_idle(c, session_id: int, timeout: float = 15.0) -> dict:
    """等队列把本轮项移除并跑完终态钩子（否则下一条 /chat 会排到旧轮次上）。"""
    end = time.time() + timeout
    snap: dict = {}
    while time.time() < end:
        snap = c.get(f"/queue?sessionId={session_id}").json().get("data") or {}
        if not snap.get("items") and not snap.get("activeTurnId"):
            return snap
        time.sleep(0.08)
    return snap


def send_chat(c, session_id: int, message: str, *, orch_mode: str,
              orch_config_id: int, model_id: int | None = None) -> str:
    body = {"sessionId": session_id, "message": message,
            "orchMode": orch_mode, "orchConfigId": orch_config_id}
    if model_id:
        body["modelId"] = model_id
    r = c.post("/chat", json=body).json()
    assert r.get("code") == 200 and r["data"].get("turnId"), r
    return r["data"]["turnId"]


def messages_of(c, session_id: int) -> list[dict]:
    return c.get(f"/session/{session_id}/messages").json().get("data") or []


def assistant_msgs(msgs: list[dict]) -> list[dict]:
    return [m for m in msgs if m.get("role") == "ASSISTANT"]


def replay_frames(turn_id: str) -> list[dict]:
    async def _collect() -> list[dict]:
        out: list[dict] = []
        async for raw in events.replay_from_db(turn_id):
            if raw.startswith("data: "):
                out.append(json.loads(raw[6:]))
        return out
    return asyncio.run(_collect())


def has_tool_result(state: AgentState, call_id: str, expected: str) -> bool:
    data = state.model_dump(mode="json")
    for msg in data.get("context") or []:
        for block in msg.get("content") or []:
            if isinstance(block, dict) and block.get("id") == call_id \
                    and block.get("state") == expected:
                return True
    return False


def main() -> None:
    ok: list[bool] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name + ((" | " + detail) if detail else ""))

    fake = DispatchModel()
    requested: list[int] = []
    original_build = models.build_model

    def fake_build(model_id: int):
        requested.append(int(model_id))
        return fake, f"e2e-model-{int(model_id)}"

    models.build_model = fake_build
    try:
        with TestClient(app) as c:
            def save_model(name: str) -> int:
                return c.post("/models", json={
                    "name": name, "provider": "openai", "modelName": name,
                    "baseUrl": "http://127.0.0.1", "apiKey": "sk-e2e",
                    "supportsFunctionCall": True, "status": True,
                }).json()["data"]["id"]

            mid_a = save_model("e2e-model-a")
            mid_b = save_model("e2e-model-b")
            default_id = models.default_model_id()
            check("准备：默认模型为后建模型（与页面模型不同）",
                  default_id == mid_b and mid_a != mid_b,
                  f"a={mid_a} b={mid_b} default={default_id}")

            def save_orch(mode: str, name: str, config: dict) -> int:
                r = c.post("/orch-agents", json={"mode": mode, "name": name,
                                                 "config": config}).json()
                assert r.get("code") == 200, r
                return int(r["data"]["id"])

            # ================= G. team 成员 index 缺失/重复 =================
            plan_missing = orch_pipelines.plan("team", {
                "id": 88, "leader": {"name": "L"},
                "members": [{"index": 0, "name": "M0"}, {"index": 2, "name": "M2"},
                            {"name": "MNew"}],
            }, "sid-plan")
            pids = [p["id"] for p in plan_missing["participants"]]
            pnames = [p["agent_name"] for p in plan_missing["participants"]]
            pkeys = [(p["agent_id_key"], p["session_key"])
                     for p in plan_missing["participants"]]
            check("G1 缺 index 成员取 max+1 且不撞已有成员",
                  pids == ["leader", "member:0", "member:2", "member:3"], str(pids))
            check("G2 team 参与者 agent_name 唯一（不互相覆盖）",
                  len(set(pnames)) == len(pnames), str(pnames))
            check("G3 team 参与者 session_key 无重复",
                  len(set(pkeys)) == len(pkeys), str(pkeys))

            plan_dup = orch_pipelines.plan("team", {
                "id": 88, "leader": {"name": "L"},
                "members": [{"index": 1, "name": "A"}, {"index": 1, "name": "B"}],
            }, "sid-plan2")
            dup_ids = [p["id"] for p in plan_dup["participants"]]
            dup_names = [p["agent_name"] for p in plan_dup["participants"]]
            check("G4 重复 index 成员自动改号",
                  dup_ids == ["leader", "member:1", "member:2"], str(dup_ids))
            check("G5 重复 index 成员 agent_name 唯一",
                  len(set(dup_names)) == len(dup_names), str(dup_names))

            # ================= D2. finished_reason 只认主执行角色 =================
            async def feed(tr: TurnRunner, evts: list) -> None:
                async def _gen():
                    for e in evts:
                        yield e
                await tr._consume(_gen(), text_chunks=[], thinking_chunks=[],
                                  tool_calls=[], calls={}, interrupted_flag={},
                                  segments=[])

            tr1 = TurnRunner("unit-fin-1", 1, {})
            tr1.primary_key = "leader_1"
            asyncio.run(feed(tr1, [
                ReplyStartEvent(session_id="s", reply_id="r-m", name="member_1_0"),
                ReplyEndEvent(session_id="s", reply_id="r-m",
                              finished_reason=ReplyFinishedReason.EXCEED_MAX_ITERS),
                ReplyStartEvent(session_id="s", reply_id="r-l", name="leader_1"),
                ReplyEndEvent(session_id="s", reply_id="r-l",
                              finished_reason=ReplyFinishedReason.COMPLETED),
            ]))
            check("D2 成员 ReplyEnd 不覆盖主角色 finished_reason",
                  tr1.finished_reason == "completed", tr1.finished_reason)

            tr2 = TurnRunner("unit-fin-2", 1, {})
            tr2.primary_key = "leader_1"
            asyncio.run(feed(tr2, [
                ReplyStartEvent(session_id="s", reply_id="r-l", name="leader_1"),
                ReplyEndEvent(session_id="s", reply_id="r-l",
                              finished_reason=ReplyFinishedReason.EXCEED_MAX_ITERS),
                ReplyStartEvent(session_id="s", reply_id="r-m", name="member_1_0"),
                ReplyEndEvent(session_id="s", reply_id="r-m",
                              finished_reason=ReplyFinishedReason.COMPLETED),
            ]))
            check("D3 主角色超限原因不被成员 completed 冲掉",
                  tr2.finished_reason == "exceed_max_iters", tr2.finished_reason)

            # ================= A. team 成员 AskUser 挂起 → 探测优先级 + 原生续答 =================
            LEADER_MARK = "E2E_TEAM_LEADER_PROMPT"
            MEMBER_MARK = "E2E_TEAM_MEMBER_PROMPT"
            team_oid = save_orch("team", "E2E Team HITL", {
                "leader": {"name": "队长", "systemPrompt": f"{LEADER_MARK} 你是团队队长",
                           "mounts": {"modelId": mid_a}},
                "members": [{"index": 0, "name": "成员A", "description": "负责方案确认",
                             "systemPrompt": f"{MEMBER_MARK} 你是成员A",
                             "mounts": {"modelId": mid_a}}],
                "reset_members": True,
            })
            team_state = {"leader": 0, "member": 0, "member_blobs": []}
            member_name = f"member_{team_oid}_0"

            def team_handler(blob: str, tools):
                if MEMBER_MARK in blob:
                    team_state["member"] += 1
                    team_state["member_blobs"].append(blob)
                    if team_state["member"] == 1:
                        return tool_resp("call_team_ask_1", "AskUser",
                                         ask_user_payload("选哪个方案？", "方案",
                                                          ["方案A", "方案B"]))
                    return text_resp("MEMBER_DONE 收到答复")
                if LEADER_MARK in blob:
                    team_state["leader"] += 1
                    if team_state["leader"] == 1:
                        return tool_resp("call_team_assign_1", "TeamAssign", {
                            "member": member_name, "prompt": "请向用户确认方案"})
                    return text_resp("LEADER_FINAL 已汇总成员结果")
                raise AssertionError("team: 无法识别调用方角色")

            fake.handler = team_handler
            requested.clear()
            sid_a = c.post("/session", json={"title": "orch-team-hitl"}).json()["data"]["id"]
            turn_a1 = send_chat(c, sid_a, "请开始", orch_mode="team",
                                orch_config_id=team_oid, model_id=mid_a)
            row_a1 = wait_turn(c, turn_a1)
            wait_idle(c, sid_a)
            check("A1 第一轮 team 成员挂起 → INTERRUPTED",
                  row_a1.get("status") == db.TURN_INTERRUPTED,
                  f"{row_a1.get('status')} | {row_a1.get('error')}")
            frame_a1 = terminal_frame(c, turn_a1, events.EVT_TURN_INTERRUPTED)
            pqs_a = frame_a1.get("pendingQuestions") or []
            check("A2 挂起问题取成员 AskUser 而非队长 TeamAssign",
                  frame_a1.get("question") == "选哪个方案？"
                  and "TeamAssign" not in str(frame_a1.get("question") or "")
                  and "TeamAssign" not in str(frame_a1.get("reason") or ""),
                  f"question={frame_a1.get('question')} reason={frame_a1.get('reason')}")
            check("A3 pendingQuestions 带结构化选项",
                  len(pqs_a) == 1
                  and [o.get("label") for o in pqs_a[0].get("options") or []]
                  == ["方案A", "方案B"], str(pqs_a)[:200])
            check("A4 team 挂起 resumable=True",
                  frame_a1.get("resumable") is True, repr(frame_a1.get("resumable")))
            msgs_a1 = assistant_msgs(messages_of(c, sid_a))
            check("A5 DB 历史消息还原问题与 resumable",
                  bool(msgs_a1) and msgs_a1[-1].get("question") == "选哪个方案？"
                  and msgs_a1[-1].get("resumable") is True
                  and len(msgs_a1[-1].get("pendingQuestions") or []) == 1,
                  str({k: msgs_a1[-1].get(k) for k in ("question", "resumable")})
                  if msgs_a1 else "no msg")
            replay_a1 = replay_frames(turn_a1)
            replay_int_a1 = next((f for f in replay_a1
                                  if f.get("type") == events.EVT_TURN_INTERRUPTED), {})
            check("A6 回放中断帧保留问题与 resumable=True",
                  replay_int_a1.get("question") == "选哪个方案？"
                  and replay_int_a1.get("resumable") is True,
                  str({k: replay_int_a1.get(k) for k in ("question", "resumable")}))
            check("A7 第一轮模型调用：队长/成员各 1 次",
                  team_state["leader"] == 1 and team_state["member"] == 1,
                  f"leader={team_state['leader']} member={team_state['member']}")

            answer_msg = json.dumps({"answers": [{
                "question": "选哪个方案？", "selected": ["方案A"], "other": None}]},
                ensure_ascii=False)
            turn_a2 = send_chat(c, sid_a, answer_msg, orch_mode="team",
                                orch_config_id=team_oid, model_id=mid_a)
            row_a2 = wait_turn(c, turn_a2)
            wait_idle(c, sid_a)
            check("A8 下一轮答复续跑完成",
                  row_a2.get("status") == db.TURN_COMPLETED,
                  f"{row_a2.get('status')} | {row_a2.get('error')}")
            check("A9 成员收到答复（第 2 次模型调用上下文含所选方案）",
                  team_state["member"] == 2
                  and "方案A" in team_state["member_blobs"][-1],
                  f"member_calls={team_state['member']}")
            check("A10 队长收到成员结果后汇总（第 2 次调用）",
                  team_state["leader"] == 2, f"leader_calls={team_state['leader']}")
            frame_a2 = terminal_frame(c, turn_a2, events.EVT_TURN_COMPLETED)
            check("A11 最终回复为队长汇总内容",
                  "LEADER_FINAL" in str(frame_a2.get("content") or ""),
                  str(frame_a2.get("content"))[:120])

            # 公共：从 plan 结果重建流水线（不传 inputs → 只组装不启动）
            async def build_unit(plan_result: dict) -> dict:
                async def _mb(mid_: int):
                    return fake, f"e2e-model-{int(mid_)}"

                async def _ab(state, ws, mdl, **kw):
                    return await build_agent(state, ws, mdl, **kw)

                return await orch_pipelines.build_pipeline_stream(
                    plan_result, user_key="local", workspace=LocalWorkspace(),
                    mounted_map={p["id"]: {"tools": [], "summary": {}}
                                 for p in plan_result["participants"]},
                    model_builder=_mb, agent_builder=_ab)

            # ================= B. goal 检查者挂起 → resumable=False + 残留挂起清理 =================
            GOAL_EXEC_MARK = "E2E_GOAL_EXECUTOR_PROMPT"
            GOAL_VER_MARK = "E2E_GOAL_VERIFIER_PROMPT"
            goal_oid = save_orch("goal", "E2E Goal HITL", {
                "executor": {"name": "执行者", "systemPrompt": f"{GOAL_EXEC_MARK} 你是执行者",
                             "mounts": {"modelId": mid_a}},
                "verifier": {"name": "检查者", "systemPrompt": f"{GOAL_VER_MARK} 你是检查者",
                             "mounts": {"modelId": mid_a}},
                "maxIters": 3, "maxRetries": 2,
            })
            goal_state = {"exec": 0, "ver": 0}

            def goal_handler(blob: str, tools):
                if GOAL_VER_MARK in blob:
                    goal_state["ver"] += 1
                    if goal_state["ver"] == 1:
                        return tool_resp("call_goal_ask_1", "AskUser",
                                         ask_user_payload("请确认是否继续？", "确认",
                                                          ["继续", "停止"]))
                    return tool_resp(f"call_goal_ver_{goal_state['ver']}",
                                     "GenerateStructuredOutput",
                                     {"result": "pass", "message": "ok"})
                if GOAL_EXEC_MARK in blob:
                    goal_state["exec"] += 1
                    return tool_resp(f"call_goal_exec_{goal_state['exec']}",
                                     "GenerateStructuredOutput",
                                     {"report": f"REPORT_{goal_state['exec']}"})
                raise AssertionError("goal: 无法识别调用方角色")

            fake.handler = goal_handler
            requested.clear()
            sid_b = c.post("/session", json={"title": "orch-goal-hitl"}).json()["data"]["id"]
            turn_b1 = send_chat(c, sid_b, "请完成目标", orch_mode="goal",
                                orch_config_id=goal_oid, model_id=mid_a)
            row_b1 = wait_turn(c, turn_b1)
            wait_idle(c, sid_b)
            check("B1 goal 检查者挂起 → INTERRUPTED",
                  row_b1.get("status") == db.TURN_INTERRUPTED,
                  f"{row_b1.get('status')} | {row_b1.get('error')}")
            frame_b1 = terminal_frame(c, turn_b1, events.EVT_TURN_INTERRUPTED)
            pqs_b = frame_b1.get("pendingQuestions") or []
            check("B2 挂起问题来自检查者 AskUser",
                  frame_b1.get("question") == "请确认是否继续？"
                  and len(pqs_b) == 1
                  and "GenerateStructuredOutput" not in str(frame_b1.get("question") or ""),
                  str(frame_b1.get("question")))
            check("B3 goal 挂起 resumable=False（下一轮开新一轮）",
                  frame_b1.get("resumable") is False, repr(frame_b1.get("resumable")))
            msgs_b1 = assistant_msgs(messages_of(c, sid_b))
            check("B4 DB 历史消息保留 resumable=False",
                  bool(msgs_b1) and msgs_b1[-1].get("resumable") is False
                  and msgs_b1[-1].get("question") == "请确认是否继续？",
                  str({k: msgs_b1[-1].get(k) for k in ("question", "resumable")})
                  if msgs_b1 else "no msg")
            replay_b1 = replay_frames(turn_b1)
            replay_int_b1 = next((f for f in replay_b1
                                  if f.get("type") == events.EVT_TURN_INTERRUPTED), {})
            check("B5 回放中断帧保留 resumable=False",
                  replay_int_b1.get("resumable") is False
                  and replay_int_b1.get("question") == "请确认是否继续？",
                  str({k: replay_int_b1.get(k) for k in ("question", "resumable")}))
            check("B6 第一轮执行者/检查者各 1 次",
                  goal_state["exec"] == 1 and goal_state["ver"] == 1, str(goal_state))

            goal_state_row = db.query_one(
                "SELECT * FROM agent_states WHERE user_key='local' AND agent_id=? "
                "AND session_key=?", (f"orch_goal_{goal_oid}", str(sid_b)))
            parked_state = (AgentState.model_validate_json(goal_state_row["state_json"])
                            if goal_state_row else AgentState())
            parked_calls = hitl.awaiting_calls(parked_state, f"verifier_{goal_oid}")
            check("B7 共享 state 中检查者仍挂起 AskUser",
                  bool(parked_calls) and parked_calls[0].id == "call_goal_ask_1",
                  str([call.id for call in parked_calls]))

            cfg_b_row = db.query_one("SELECT * FROM orch_configs WHERE id=?", (goal_oid,))
            cfg_b_loaded = {**db.jload(cfg_b_row["config_json"], {}),
                            "id": int(cfg_b_row["id"])}
            plan_b = orch_pipelines.plan("goal", cfg_b_loaded, sid_b)
            built_b = asyncio.run(build_unit(plan_b))
            calls_before_close = len(fake.calls)
            ver_agent = built_b["agents"]["verifier"]
            shared_state = ver_agent.state
            tr_close = TurnRunner("unit-close", sid_b, {})
            asyncio.run(tr_close._close_interrupted(built_b, None))
            check("B8 _close_interrupted 逐参与者闭合共享 state 上的检查者挂起",
                  not hitl.awaiting_calls(shared_state, ver_agent.name)
                  and has_tool_result(shared_state, "call_goal_ask_1",
                                      ToolResultState.INTERRUPTED.value),
                  str([call.id for call in hitl.awaiting_calls(shared_state, ver_agent.name)]))
            check("B9 闭合挂起不需要再调用模型",
                  len(fake.calls) == calls_before_close,
                  f"{calls_before_close} -> {len(fake.calls)}")

            turn_b2 = send_chat(c, sid_b, "继续", orch_mode="goal",
                                orch_config_id=goal_oid, model_id=mid_a)
            row_b2 = wait_turn(c, turn_b2)
            wait_idle(c, sid_b)
            check("B10 残留挂起清理后下一轮正常完成（不撞 _check_incoming_event）",
                  row_b2.get("status") == db.TURN_COMPLETED,
                  f"{row_b2.get('status')} | {row_b2.get('error')}")
            check("B11 第二轮执行者/检查者各再跑 1 次（总 2 次）",
                  goal_state["exec"] == 2 and goal_state["ver"] == 2, str(goal_state))
            after_row = db.query_one(
                "SELECT * FROM agent_states WHERE user_key='local' AND agent_id=? "
                "AND session_key=?", (f"orch_goal_{goal_oid}", str(sid_b)))
            after_state = (AgentState.model_validate_json(after_row["state_json"])
                           if after_row else AgentState())
            check("B12 落库 state 里旧 AskUser 已闭合为 interrupted 且无挂起",
                  has_tool_result(after_state, "call_goal_ask_1", "interrupted")
                  and not hitl.awaiting_calls(after_state, f"verifier_{goal_oid}")
                  and not hitl.awaiting_calls(after_state, f"executor_{goal_oid}"),
                  str([call.id for call in
                       hitl.awaiting_calls(after_state, f"verifier_{goal_oid}")]))

            # ================= C. GoalPipeline verifier_reset_context=False =================
            G2_EXEC_MARK = "E2E_G2_EXECUTOR_PROMPT"
            G2_VER_MARK = "E2E_G2_VERIFIER_PROMPT"
            goal2_oid = save_orch("goal", "E2E Goal Reset", {
                "executor": {"name": "改执行者", "systemPrompt": f"{G2_EXEC_MARK} 你是执行者",
                             "mounts": {"modelId": mid_a}},
                "verifier": {"name": "改检查者", "systemPrompt": f"{G2_VER_MARK} 你是检查者",
                             "mounts": {"modelId": mid_a}},
                "maxIters": 3, "maxRetries": 2,
            })
            g2_state = {"exec": 0, "ver": 0, "ver_blobs": []}

            def g2_handler(blob: str, tools):
                if G2_VER_MARK in blob:
                    g2_state["ver"] += 1
                    g2_state["ver_blobs"].append(blob)
                    if g2_state["ver"] == 1:
                        return tool_resp("call_g2_ver_1", "GenerateStructuredOutput",
                                         {"result": "fail", "message": "再改改"})
                    return tool_resp("call_g2_ver_2", "GenerateStructuredOutput",
                                     {"result": "pass", "message": "ok"})
                if G2_EXEC_MARK in blob:
                    g2_state["exec"] += 1
                    report = ("REPORT_FIRST_MARKER 初版" if g2_state["exec"] == 1
                              else "REPORT_SECOND_MARKER 修订")
                    return tool_resp(f"call_g2_exec_{g2_state['exec']}",
                                     "GenerateStructuredOutput", {"report": report})
                raise AssertionError("goal2: 无法识别调用方角色")

            fake.handler = g2_handler
            cfg_c_row = db.query_one("SELECT * FROM orch_configs WHERE id=?", (goal2_oid,))
            cfg_c_loaded = {**db.jload(cfg_c_row["config_json"], {}),
                            "id": int(cfg_c_row["id"])}
            plan_c = orch_pipelines.plan("goal", cfg_c_loaded, "sid-c-unit")
            built_c = asyncio.run(build_unit(plan_c))
            check("C1 GoalPipeline.verifier_reset_context=False",
                  getattr(built_c["pipeline"], "verifier_reset_context", None) is False,
                  repr(getattr(built_c["pipeline"], "verifier_reset_context", None)))

            sid_c = c.post("/session", json={"title": "orch-goal-reset"}).json()["data"]["id"]
            turn_c1 = send_chat(c, sid_c, "GOAL_ORIGIN_MARKER 请完成目标",
                                orch_mode="goal", orch_config_id=goal2_oid, model_id=mid_a)
            row_c1 = wait_turn(c, turn_c1)
            wait_idle(c, sid_c)
            check("C2 验证失败后重试轮完成",
                  row_c1.get("status") == db.TURN_COMPLETED,
                  f"{row_c1.get('status')} | {row_c1.get('error')}")
            check("C3 执行者/检查者各 2 次调用（fail → 重试 → pass）",
                  g2_state["exec"] == 2 and g2_state["ver"] == 2, str(g2_state))
            check("C4 第二次验证仍能看到第一轮执行报告（上下文未被清空）",
                  len(g2_state["ver_blobs"]) == 2
                  and "REPORT_FIRST_MARKER" in g2_state["ver_blobs"][1],
                  f"ver_calls={g2_state['ver']}")

            # ================= D. model_builder 去 selected_model 回退 =================
            D_LEADER_MARK = "E2E_D_TEAM_LEADER_PROMPT"
            d_oid = save_orch("team", "E2E Team ModelId", {
                "leader": {"name": "D队长", "systemPrompt": f"{D_LEADER_MARK} 你是队长",
                           "mounts": {}},
                "members": [{"index": 0, "name": "D组员", "description": "组员",
                             "systemPrompt": "E2E_D_TEAM_MEMBER_PROMPT",
                             "mounts": {}}],
            })

            def d_handler(blob: str, tools):
                if D_LEADER_MARK in blob:
                    return text_resp("LEADER_ONLY 你好")
                raise AssertionError("team-modelid: 非队长成员不应被调用/取到页面模型")

            fake.handler = d_handler
            requested.clear()
            sid_d = c.post("/session", json={"title": "orch-team-modelid"}).json()["data"]["id"]
            turn_d1 = send_chat(c, sid_d, "你好", orch_mode="team",
                                orch_config_id=d_oid, model_id=mid_a)
            row_d1 = wait_turn(c, turn_d1)
            wait_idle(c, sid_d)
            check("D1 未配模型的团队成员落默认模型（不继承页面 selected_model）",
                  requested == [mid_a, default_id],
                  f"requested={requested} expect=[{mid_a}, {default_id}]")
            check("D4 轮级 model_name 取主执行角色（队长）模型",
                  row_d1.get("status") == db.TURN_COMPLETED
                  and str(row_d1.get("model_name") or "") == f"e2e-model-{mid_a}",
                  f"status={row_d1.get('status')} model_name={row_d1.get('model_name')}")

            # ================= E. cfg_id 统一用本地自增 id =================
            E_MARK = "E2E_SINGLE_PROMPT"
            e_cfg = {"systemPrompt": f"{E_MARK} 你是单智能体",
                     "mounts": {"modelId": mid_a}}
            e_oid1 = save_orch("single", "E2E Single 1", dict(e_cfg))
            e_oid2 = save_orch("single", "E2E Single 2", dict(e_cfg))
            db.execute("UPDATE orch_configs SET cloud_id=? WHERE id=?", (e_oid1, e_oid2))

            def single_handler(blob: str, tools):
                if E_MARK in blob:
                    return text_resp("SINGLE_OK")
                raise AssertionError("single: 无法识别调用方角色")

            fake.handler = single_handler
            sid_e = c.post("/session", json={"title": "orch-single-cfgid"}).json()["data"]["id"]
            expected_state_ids = sorted([f"orch_single_{e_oid1}", f"orch_single_{e_oid2}"])

            def state_ids(session_id: int) -> list[str]:
                rows = db.query(
                    "SELECT agent_id FROM agent_states WHERE user_key='local' "
                    "AND session_key=?", (str(session_id),))
                return sorted(r["agent_id"] for r in rows)

            for label, oid_ in (("E1", e_oid1), ("E2", e_oid2)):
                tid = send_chat(c, sid_e, f"{label} 单智能体消息", orch_mode="single",
                                orch_config_id=oid_, model_id=mid_a)
                row = wait_turn(c, tid)
                wait_idle(c, sid_e)
                check(f"{label} single 轮次完成", row.get("status") == db.TURN_COMPLETED,
                      f"{row.get('status')} | {row.get('error')}")
            check("E3 cloud_id 撞本地 id 时仍按本地 id 各建 state（两条 orch_single_*）",
                  state_ids(sid_e) == expected_state_ids,
                  f"got={state_ids(sid_e)} expect={expected_state_ids}")

            drifted_cloud_id = e_oid2 + 500000
            db.execute("UPDATE orch_configs SET cloud_id=? WHERE id=?",
                       (drifted_cloud_id, e_oid2))
            tid_e4 = send_chat(c, sid_e, "E4 回填 cloud_id 后继续", orch_mode="single",
                               orch_config_id=e_oid2, model_id=mid_a)
            row_e4 = wait_turn(c, tid_e4)
            wait_idle(c, sid_e)
            got_after = state_ids(sid_e)
            check("E4 sync-cloud 回填 cloud_id 后 state 键不漂移",
                  row_e4.get("status") == db.TURN_COMPLETED
                  and got_after == expected_state_ids
                  and f"orch_single_{drifted_cloud_id}" not in got_after,
                  f"got={got_after}")

            # ================= F. 云端拉取把 status 写入 status 列 =================
            base = 7000000 + int(time.time()) % 1000000
            f_status = {base: 0, base + 1: 1}

            class FakeCloud:
                async def orch_page(self, mode):
                    if mode != "single":
                        return []
                    return [{"id": base, "name": "e2e-cloud-disabled"},
                            {"id": base + 1, "name": "e2e-cloud-enabled"}]

                async def orch_detail(self, mode, cid):
                    if cid == base:
                        return {"name": "e2e-cloud-disabled", "purpose": "p",
                                "status": f_status[base],
                                "systemPrompt": "云端停用配置", "mounts": {}}
                    return {"name": "e2e-cloud-enabled", "purpose": "p",
                            "status": f_status[base + 1],
                            "systemPrompt": "云端启用配置", "mounts": {}}

            orig_cloud = catalog_router.CloudClient
            catalog_router.CloudClient = FakeCloud
            try:
                pull1 = c.post("/orch-agents/pull-cloud",
                               json={"modes": ["single"]}).json()
                check("F1 拉取接口成功", pull1.get("code") == 200,
                      str(pull1.get("message")))
                row_off = db.query_one(
                    "SELECT * FROM orch_configs WHERE cloud_id=? AND mode='single'",
                    (base,))
                row_on = db.query_one(
                    "SELECT * FROM orch_configs WHERE cloud_id=? AND mode='single'",
                    (base + 1,))
                check("F2 云端停用配置落库 status=0",
                      bool(row_off) and int(row_off["status"]) == 0,
                      str(row_off and row_off["status"]))
                check("F3 云端启用配置落库 status=1",
                      bool(row_on) and int(row_on["status"]) == 1,
                      str(row_on and row_on["status"]))
                listed = (c.get("/orch-agents?mode=single").json().get("data")
                          or {}).get("items") or []
                listed_ids = {i.get("cloud_id") for i in listed}
                check("F4 停用配置不出现在可用列表，启用配置出现",
                      base not in listed_ids and (base + 1) in listed_ids,
                      f"off_in={base in listed_ids} on_in={(base + 1) in listed_ids}")
                f_status[base] = 1
                pull2 = c.post("/orch-agents/pull-cloud",
                               json={"modes": ["single"]}).json()
                row_off2 = db.query_one(
                    "SELECT * FROM orch_configs WHERE cloud_id=? AND mode='single'",
                    (base,))
                count_row = db.query_one(
                    "SELECT COUNT(*) AS c FROM orch_configs WHERE cloud_id=? "
                    "AND mode='single'", (base,))
                check("F5 重拉时停用→启用能更新 status 且不重复插入",
                      pull2.get("code") == 200 and bool(row_off2)
                      and int(row_off2["status"]) == 1
                      and int(count_row["c"]) == 1,
                      f"status={row_off2 and row_off2['status']} "
                      f"count={count_row and count_row['c']}")
            finally:
                catalog_router.CloudClient = orig_cloud
    finally:
        models.build_model = original_build

    print(f"\nRESULT: {sum(ok)} / {len(ok)} passed")
    sys.exit(0 if all(ok) else 1)


if __name__ == "__main__":
    main()
