# -*- coding: utf-8 -*-
"""智能体编排流水线（单/团队/SOP/目标四模式，agentscope pipeline 真实执行）。

与云端 service_harness/agent/orch_pipelines.py 同源：
- 编排元数据（config_json）与云端 tb_orch_* 保持同一份字段口径，桌面端创建的
  配置推送到云端后，云端同账号可见；云端配置拉到桌面端即可直接实例化执行；
- AgentState 从云端 RedisStorage 换成本地 SQLite（agent_states 表）；
- TeamPipeline / GoalPipeline / SOPEngine 全部使用同源 agentscope 原生实现。
"""
from __future__ import annotations

from typing import Any, Optional

from agentscope.state import AgentState

from . import db

DEFAULT_MAX_ITERS = 200
PLACEHOLDER_ROLES = ("leader", "member_", "executor", "verifier")


def _is_placeholder(name: str) -> bool:
    for role in PLACEHOLDER_ROLES:
        if name == role:
            return True
        if name.startswith(role) and (name[len(role)] == "_" or name[len(role)].isdigit()):
            return True
    return False


def _role_label(snapshot: dict, fallback: str) -> str:
    name = str((snapshot or {}).get("name") or "").strip()
    if not name or _is_placeholder(name):
        return fallback
    return name[:64]


def _participant(*, id_: str, agent_id_key: str, session_key: str, agent_name: str,
                 snapshot: dict, state_group: Optional[str] = None,
                 description: str = "", subject: str = "", max_attempts: int = 3,
                 label: str = "", memory_owner: bool = False,
                 prompt_suffix: str = "") -> dict:
    snapshot = snapshot or {}
    return {
        "id": id_, "agent_id_key": agent_id_key, "session_key": session_key,
        "state_group": state_group, "agent_name": agent_name, "label": label,
        "system_prompt": snapshot.get("systemPrompt") or snapshot.get("system_prompt"),
        "prompt_suffix": prompt_suffix,
        "mounts": snapshot.get("mounts") or {},
        "description": description or snapshot.get("description") or "",
        "subject": subject, "max_attempts": max_attempts,
        "memory_owner": bool(memory_owner),
    }


def plan(mode: str, cfg: dict, session_id: Any) -> dict:
    cid = int(cfg.get("config_id") or cfg.get("id") or 0)
    sid = str(session_id)
    if mode == "team":
        return _plan_team(cid, sid, cfg)
    if mode == "goal":
        return _plan_goal(cid, sid, cfg)
    if mode == "sop":
        return _plan_sop(cid, sid, cfg)
    raise ValueError(f"未知的编排模式: {mode}")


def _team_leader_suffix(members: list[tuple]) -> str:
    """队长系统提示词追加段：团队成员名册 + TeamAssign 分派约定。

    TeamAssign 工具描述里虽然带成员清单，但队长自己的 system_prompt 通常只是
    一段角色人设——实测模型看不到「有成员可用」时从不调用 TeamAssign，整轮变成
    队长独角戏甚至否认团队存在。这里把名册与分派规则明确写进提示词。
    members 每项为 (label, description)。
    """
    lines = []
    for label, desc in members:
        lines.append(f"- {label}：{desc}" if desc else f"- {label}")
    return (
        "\n\n【团队成员】\n"
        "你是一个多智能体团队的队长，可以调用 TeamAssign 工具把子任务分派给下列成员"
        "（成员标识与职责以 TeamAssign 工具说明为准）：\n"
        + "\n".join(lines)
        + "\n\n分派规则：\n"
        "1. 需要成员参与时，必须调用 TeamAssign 分派任务，不要把成员擅长的工作全部自己做完；\n"
        "2. 每次分派的 prompt 要写清完整背景、输入与期望产出——成员看不到你和用户的对话历史；\n"
        "3. 成员结果返回后再由你汇总答复用户；不要替成员编造回复，"
        "也不要向用户声称团队里没有其他成员。"
    )


def _plan_team(cid: int, sid: str, cfg: dict) -> dict:
    leader_snap = cfg.get("leader") or {}
    members = cfg.get("members") or []
    specs = []
    member_ids = []
    # 成员 index 可能来自云端配置，与本地新增的缺失 index 成员混用：
    # 直接用 len 兜底会与已有 index 撞车（同一 member:{index}/session_key/
    # agent_name 重复，agents 字典被覆盖），兜底取 max+1 保证唯一
    used_indexes: set[int] = set()
    for m in members:
        raw_index = m.get("index")
        try:
            index: Optional[int] = int(raw_index) if raw_index is not None else None
        except (TypeError, ValueError):
            index = None
        if index is None or index in used_indexes:
            index = (max(used_indexes) + 1) if used_indexes else 0
        used_indexes.add(index)
        mid = f"member:{index}"
        member_ids.append(mid)
        label = _role_label(m, f"成员{index + 1}")
        specs.append((mid, index, label, str(m.get("description") or "").strip(), m))
    if not member_ids:
        raise ValueError("团队模式至少需要一个成员")
    leader = _participant(id_="leader", agent_id_key=f"orch_team_{cid}_leader",
                          session_key=sid, agent_name=f"leader_{cid}",
                          snapshot=leader_snap, label=_role_label(leader_snap, "队长"),
                          prompt_suffix=_team_leader_suffix(
                              [(label, desc) for _, _, label, desc, _ in specs]),
                          memory_owner=True)
    participants = [leader]
    for mid, index, label, desc, m in specs:
        participants.append(_participant(
            id_=mid, agent_id_key=f"orch_team_{cid}_member",
            session_key=f"{sid}:{index}", agent_name=f"member_{cid}_{index}",
            snapshot=m, description=desc, label=label))
    return {"participants": participants, "primary_id": "leader",
            "pipeline": {"kind": "team", "leader_id": "leader",
                         "member_ids": member_ids,
                         "reset_members": bool(cfg.get("reset_members", True))}}


def _plan_goal(cid: int, sid: str, cfg: dict) -> dict:
    executor_snap = cfg.get("executor") or {}
    verifier_snap = cfg.get("verifier") or {}
    executor = _participant(id_="executor", agent_id_key=f"orch_goal_{cid}",
                            session_key=sid, agent_name=f"executor_{cid}",
                            snapshot=executor_snap, state_group="shared",
                            label=_role_label(executor_snap, "执行者"), memory_owner=True)
    verifier = _participant(id_="verifier", agent_id_key=f"orch_goal_{cid}",
                            session_key=sid, agent_name=f"verifier_{cid}",
                            snapshot=verifier_snap, state_group="shared",
                            label=_role_label(verifier_snap, "检查者"), memory_owner=False)
    return {"participants": [executor, verifier], "primary_id": "executor",
            "pipeline": {"kind": "goal", "executor_id": "executor",
                         "verifier_id": "verifier",
                         "max_iters": int(cfg.get("maxIters") or cfg.get("max_iters") or 10),
                         "max_retries": int(cfg.get("maxRetries") or cfg.get("max_retries") or 3)}}


def _plan_sop(cid: int, sid: str, cfg: dict) -> dict:
    participants, steps = [], []
    for i, step in enumerate(cfg.get("steps") or []):
        exec_id, ver_id = f"step{i}:exec", f"step{i}:ver"
        exec_snap = step.get("executor") or {}
        participants.append(_participant(
            id_=exec_id, agent_id_key=f"orch_sop_{cid}", session_key=sid,
            agent_name=f"sop{cid}_step{i}_exec", snapshot=exec_snap,
            state_group="shared", subject=step.get("subject") or f"step{i}",
            description=step.get("description") or "",
            max_attempts=int(step.get("maxAttempts") or step.get("max_attempts") or 3),
            label=_role_label(exec_snap, f"节点{i + 1}执行者"), memory_owner=True))
        ver = None
        if step.get("verifier"):
            ver_snap = step["verifier"]
            participants.append(_participant(
                id_=ver_id, agent_id_key=f"orch_sop_{cid}", session_key=sid,
                agent_name=f"sop{cid}_step{i}_ver", snapshot=ver_snap,
                state_group="shared", label=_role_label(ver_snap, f"节点{i + 1}检查者"),
                memory_owner=False))
            ver = ver_id
        steps.append({"subject": step.get("subject") or f"step{i}",
                      "description": step.get("description") or "",
                      "max_attempts": int(step.get("maxAttempts") or step.get("max_attempts") or 3),
                      "executor_id": exec_id, "verifier_id": ver})
    if not steps:
        raise ValueError("SOP 至少需要一个流程节点")
    return {"participants": participants, "primary_id": steps[0]["executor_id"],
            "pipeline": {"kind": "sop", "name": cfg.get("name") or "sop", "steps": steps}}


def load_state(user_key: str, agent_id_key: str, session_key: str) -> AgentState:
    raw = db.get_agent_state(user_key, agent_id_key, session_key)
    if raw:
        try:
            return AgentState.model_validate_json(raw)
        except Exception:  # noqa: BLE001  状态损坏时起新 state，不阻断开聊
            pass
    return AgentState()


def persist_state(user_key: str, agent_id_key: str, session_key: str, state: AgentState) -> None:
    try:
        db.upsert_agent_state(user_key, agent_id_key, session_key, state.model_dump_json())
    except Exception:  # noqa: BLE001
        pass


async def build_pipeline_stream(
    plan_result: dict, *, user_key: str, workspace: Any,
    mounted_map: dict, model_builder,
    agent_builder, permission_mode: str = "bypass",
    turn_id: str = "", on_approval=None, inputs: Any = None,
) -> dict:
    from agentscope.pipeline import GoalPipeline, TeamMember, TeamPipeline
    from agentscope.sop import SOP, SOPEngine, SOPStep

    participants = plan_result["participants"]
    primary_id = plan_result["primary_id"]

    states: dict[str, AgentState] = {}
    for p in participants:
        gk = p["state_group"] or p["id"]
        if gk not in states:
            states[gk] = load_state(user_key, p["agent_id_key"], p["session_key"])

    agents: dict[str, Any] = {}
    model_names: dict[str, str] = {}
    for p in participants:
        bundle = mounted_map.get(p["id"]) or {}
        model_id = int((p["mounts"] or {}).get("modelId") or 0)
        model, model_name = await model_builder(model_id)
        model_names[p["id"]] = model_name
        agents[p["id"]] = await agent_builder(
            states[p["state_group"] or p["id"]], workspace, model,
            mounted_tools=bundle.get("tools"),
            mount_summary=bundle.get("summary"),
            system_prompt=p["system_prompt"], agent_name=p["agent_name"],
            prompt_suffix=p.get("prompt_suffix") or "",
            enable_memory=bool(p.get("memory_owner")),
            permission_mode=permission_mode, turn_id=turn_id,
            on_approval=on_approval,
        )

    meta = plan_result["pipeline"]
    if meta["kind"] == "team":
        members = [TeamMember(agent=agents[mid],
                              description=_member_desc(participants, mid))
                   for mid in meta["member_ids"]]
        pipeline = TeamPipeline(leader=agents[meta["leader_id"]], members=members,
                                reset_members=meta["reset_members"])
    elif meta["kind"] == "goal":
        # executor/verifier 共享同一 AgentState；verifier_reset_context 默认 True
        # 会在验证失败时清空 context（连用户目标与执行报告一起清掉，重试等于盲改）
        pipeline = GoalPipeline(executor=agents[meta["executor_id"]],
                                verifier=agents[meta["verifier_id"]],
                                verifier_reset_context=False,
                                max_iters=meta["max_iters"],
                                max_retries=meta["max_retries"])
    else:
        steps = [SOPStep(subject=s["subject"], description=s["description"],
                         executor=agents[s["executor_id"]],
                         verifier=agents[s["verifier_id"]] if s["verifier_id"] else None,
                         max_attempts=s["max_attempts"]) for s in meta["steps"]]
        pipeline = SOPEngine(SOP(name=meta["name"], steps=steps))

    seen, persist = set(), []
    for p in participants:
        gk = p["state_group"] or p["id"]
        if gk in seen:
            continue
        seen.add(gk)
        persist.append((p["agent_id_key"], p["session_key"], states[gk]))
    return {"stream": pipeline.reply_stream(inputs) if inputs is not None else None,
            "primary": agents[primary_id], "primary_id": primary_id,
            "agents": agents, "persist": persist, "pipeline": pipeline,
            "model_names": model_names}


def _member_desc(participants: list, member_id: str) -> str:
    """成员职责描述（TeamAssign 工具描述里展示给队长看的那一行）。

    带展示名优先：只有 description 时模型看到的是内部技术名 member_3_0；
    云端部分配置的成员 description 为空，必须回落展示名而不是空串。
    """
    for p in participants:
        if p.get("id") == member_id:
            label = str(p.get("label") or "").strip()
            desc = str(p.get("description") or "").strip()
            if label and desc:
                return f"{label} — {desc}"[:200]
            return (label or desc or p.get("agent_name") or member_id)[:200]
    return member_id

