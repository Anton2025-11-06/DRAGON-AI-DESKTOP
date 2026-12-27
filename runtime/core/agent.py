# -*- coding: utf-8 -*-
"""桌面端智能体组装：与云端 service_harness/agent/harness_agent.py 同源。

AgentState + LocalWorkspace + agentscope ChatModel → agentscope Agent；
接入 AgenticMemoryMiddleware（agentscope 原生长期记忆）、AutonomyGuard、
ToolErrorRecovery，以及桌面端独有的工具权限审批中间件。
"""
from __future__ import annotations

import copy
import os
from typing import Any, Optional

from agentscope.agent import Agent, ContextConfig, InjectionConfig, ReActConfig
from agentscope.middleware import AgenticMemoryMiddleware
from agentscope.permission import AdditionalWorkingDirectory, PermissionMode
from agentscope.state import AgentState
from agentscope.tool import (
    AskUser, Bash, Edit, Glob, Grep, PowerShell, Read, TaskCreate, TaskGet,
    TaskList, TaskUpdate, Toolkit, Write,
)

from . import config
from .guidance import GuidanceMiddleware
from .middlewares import (
    ApprovalMiddleware, AutonomyGuard, PathLockMiddleware, PruneOldScreenshots,
    ToolErrorRecovery,
)
from .prompts import (
    MEMORY_INSTRUCTIONS_ZH, RUNTIME_STATE_TEMPLATE, WINDOWS_BASH_DESCRIPTION,
    append_windows_appendix, render_base_prompt,
)
from .purpose import purpose_middlewares, with_purpose_schema
from .tools import PresentLink, PresentOutput

AGENT_ID = "harness_agent"
AGENT_NAME = "deep_explore"
AGENT_LABEL = "深度探索"
DEFAULT_MAX_ITERS = 200


def _injection_config() -> InjectionConfig:
    return InjectionConfig(
        timezone="Asia/Shanghai",
        time_interval=0.5,
        tool_retries_limit=3,
        template=RUNTIME_STATE_TEMPLATE,
    )


def _context_config() -> ContextConfig:
    return ContextConfig(compression_fallback_to_truncation=True,
                         compression_tool_enabled=True)


def apply_permission_policy(state: AgentState, workdir: str,
                            permission_mode: str = config.PERMISSION_BYPASS) -> None:
    """必须在构造 Agent 之前写 state.permission_context（与云端同款不变量）。

    桌面端「每次询问」由 ApprovalMiddleware 在工具执行前统一弹确认，因此
    agentscope 内置 permission_context 恒设 BYPASS，避免双层确认互相抢占。
    """
    ctx = state.permission_context
    ctx.mode = PermissionMode.BYPASS
    ctx.working_directories[workdir] = AdditionalWorkingDirectory(
        path=workdir, source="session",
    )


def _memory_middlewares(workspace: Any) -> list:
    workdir = str(getattr(workspace, "workdir", "") or "")
    get_backend = getattr(workspace, "get_backend", None)
    if not workdir or not callable(get_backend):
        return []
    try:
        backend = get_backend()
    except Exception:  # noqa: BLE001
        return []
    # 默认的 DEFAULT_MEMORY_INSTRUCTIONS 是 300 行英文长模板，逐轮喷在系统提示里，
    # 模型基本当背景噪声（实际跑下来 MEMORY.md 一直是空的）。换成中文短模板：
    # 记什么 / 不记什么 / 怎么写 / 何时读 压到一屏，并把 {memory_dir} 交给 middleware 填。
    params = AgenticMemoryMiddleware.Parameters(
        memory_instructions=MEMORY_INSTRUCTIONS_ZH,
    )
    return [AgenticMemoryMiddleware(workdir=workdir, backend=backend,
                                    parameters=params)]


async def build_toolkit(workspace: Any, mounted_tools: list | None = None,
                        *, permission_mode: str = config.PERMISSION_BYPASS,
                        turn_id: str = "", on_approval=None) -> Toolkit:
    backend = workspace.get_backend()

    def _middlewares() -> list:
        mws = purpose_middlewares()
        if permission_mode == config.PERMISSION_ASK and turn_id:
            mws = [ApprovalMiddleware(turn_id=turn_id, on_request=on_approval), *mws]
        return mws

    def _write_middlewares() -> list:
        # 审批在最外层（等用户点授权的工夫不占锁），路径锁收在工具执行前
        return [*_middlewares(), PathLockMiddleware()]

    def _windows_bash(tool: Any) -> Any:
        # Bash 工具在 Windows 上由 cmd.exe 执行；upstream 的英文 bash 描述会诱导模型写 Unix 命令。
        if os.name != "nt":
            return tool
        tool.description = WINDOWS_BASH_DESCRIPTION
        schema = copy.deepcopy(getattr(tool, "input_schema", None) or {})
        props = schema.get("properties") if isinstance(schema, dict) else None
        if isinstance(props, dict) and isinstance(props.get("command"), dict):
            props["command"]["description"] = "The Windows cmd.exe command to execute (not bash)."
        tool.input_schema = schema
        return tool

    def _parallel_write(tool: Any) -> Any:
        # 写多个文件时让 Agent 把它们放进同一个并发批次；写同一个文件由
        # PathLockMiddleware 排队。is_concurrency_safe 在 agentscope 里只被
        # _batch_tool_calls 读（权限检查看 is_read_only），改它不影响审批口径。
        tool.is_concurrency_safe = True
        return tool

    builtins = [
        Read(backend=backend, middlewares=_middlewares()),
        Glob(backend=backend, middlewares=_middlewares()),
        Grep(backend=backend, middlewares=_middlewares()),
        _parallel_write(Write(backend=backend, middlewares=_write_middlewares())),
        _parallel_write(Edit(backend=backend, middlewares=_write_middlewares())),
        *([PowerShell(backend=backend, cwd=workspace.workdir, middlewares=_middlewares())]
          if os.name == "nt" else []),
        _windows_bash(Bash(backend=backend, cwd=workspace.workdir, middlewares=_middlewares())),
        TaskCreate(middlewares=purpose_middlewares()),
        TaskUpdate(middlewares=purpose_middlewares()),
        TaskList(middlewares=purpose_middlewares()),
        TaskGet(middlewares=purpose_middlewares()),
    ]
    return Toolkit(
        [
            AskUser(),
            PresentOutput(),
            PresentLink(),
            *(with_purpose_schema(tool) for tool in builtins),
            *(mounted_tools or []),
        ],
        skills_or_loaders=await workspace.list_skills(agent_id=AGENT_ID),
    )


async def _build_system_prompt(workspace: Any, mount_summary: Optional[dict] = None,
                               base_prompt: Optional[str] = None,
                               prompt_suffix: str = "") -> str:
    if base_prompt is None:
        base_prompt = render_base_prompt(str(getattr(workspace, "workdir", "")))
    else:
        # 编排模式会传入自定义 systemPrompt，不经过 render_base_prompt；这里补上
        # Windows 命令附录，避免 PowerShell / cmd 约束在编排模式下丢失。
        base_prompt = append_windows_appendix(base_prompt)
    prompt = base_prompt + _mount_section(mount_summary)
    if prompt_suffix:
        prompt += prompt_suffix
    instructions = getattr(workspace, "get_instructions", None)
    if callable(instructions):
        try:
            extra = await instructions()
            if extra:
                prompt = f"{prompt}\n\n{extra}"
        except Exception:  # noqa: BLE001
            pass
    return prompt


def _mount_section(summary: Optional[dict]) -> str:
    summary = summary or {}
    lines: list[str] = []
    kb_names = summary.get("kbNames") or []
    if kb_names:
        lines.append(f"- 知识库：可用 kb_search 检索（挂载：{'、'.join(map(str, kb_names))}）。")
    for item in summary.get("mcpNames") or []:
        lines.append(f"- MCP 连接器：{item}（mcp_ 前缀工具）。")
    builtin_names = summary.get("builtinMcpNames") or []
    if builtin_names:
        lines.append(f"- 内置 MCP 连接器：{'、'.join(map(str, builtin_names))}"
                     "（computer_use_ 前缀工具，可直接查看/激活窗口、截图、点击、拖拽、滚动、输入文本与按键）。")
        lines.append("  使用电脑操控时严格按「看 → 动 → 看」闭环操作，又快又准：")
        lines.append("  1) 先看清楚：用 list_windows / get_window_state / screenshot 看当前界面（只需一次）。"
                     "所有截图都叠加了坐标网格，网格线上标注的数字就是屏幕绝对坐标；"
                     "click/move_mouse/drag/scroll 的坐标直接填网格数字，不要自己换算缩放。")
        lines.append("  2) 一步一动：每次只做一个动作；click/drag/scroll/type_text/press_key/activate_window"
                     "成功后会自动返回动作后的最新截图（带网格），直接看新截图确认结果并定位下一步，"
                     "不要为看结果再单独调 screenshot/get_window_state（省一轮往返）。")
        lines.append("  3) 优先高效路径：能用快捷键（press_key，如 enter/ctrl+a/ctrl+c/ctrl+v/alt+tab）就不点鼠标；"
                     "文本用 type_text 整段一次输入（支持中文与 \\n 换行）；改输入框内容先 ctrl+a 再输入；"
                     "滚动时在目标区域给 x/y 或传 window 在中心滚动。")
        lines.append("  4) 动作后截图无变化：先想是否焦点/窗口不对（activate_window）、坐标是否落在控件上，"
                     "不要盲目重复同一个动作；连续多次无效时如实告诉用户卡在哪里。")
        lines.append("  5) 操控动作期间用户屏幕顶部会显示「DRAGON-AI正在操作，ESC取消」，用户按 ESC 会立即中断本轮——"
                     "收到「已被用户取消」后立刻停止操控，不要重试，改为向用户说明停在哪一步。")
        lines.append("  6) 完成任务后直接向用户总结做了什么、结果如何，不要做多余操作。")
    if summary.get("skillNames"):
        lines.append(f"- 技能：{'、'.join(summary['skillNames'])}（本地技能仓库已种入工作区）。")
    if summary.get("toolNames"):
        lines.append(f"- 平台工具：{'、'.join(summary['toolNames'])}。")
    return "\n\n【本轮挂载的平台能力】\n" + "\n".join(lines) if lines else ""


async def build_agent(
    state: AgentState,
    workspace: Any,
    model: Any,
    mounted_tools: list | None = None,
    mount_summary: Optional[dict] = None,
    *,
    system_prompt: Optional[str] = None,
    prompt_suffix: str = "",
    agent_name: str = AGENT_NAME,
    max_iters: int = DEFAULT_MAX_ITERS,
    enable_memory: bool = True,
    permission_mode: str = config.PERMISSION_BYPASS,
    turn_id: str = "",
    on_approval=None,
) -> Agent:
    apply_permission_policy(state, str(getattr(workspace, "workdir", "")), permission_mode)
    return Agent(
        name=agent_name,
        system_prompt=await _build_system_prompt(workspace, mount_summary, system_prompt,
                                                 prompt_suffix),
        model=model,
        state=state,
        toolkit=await build_toolkit(workspace, mounted_tools,
                                    permission_mode=permission_mode,
                                    turn_id=turn_id, on_approval=on_approval),
        middlewares=[*(_memory_middlewares(workspace) if enable_memory else []),
                     *([GuidanceMiddleware(turn_id)] if turn_id else []),
                     PruneOldScreenshots(keep=1),
                     AutonomyGuard(max_nudges=3),
                     ToolErrorRecovery(max_recoveries=3)],
        offloader=workspace,
        react_config=ReActConfig(max_iters=max_iters),
        injection_config=_injection_config(),
        context_config=_context_config(),
    )
