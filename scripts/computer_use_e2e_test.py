# -*- coding: utf-8 -*-
"""内置电脑操控（Computer Use）MCP 的 E2E 回归。

用确定性假模型驱动真实 FastAPI sidecar + TurnRunner（不访问外部 API、不真实移动鼠标/点击），覆盖：
A. 内置连接器 seed（幂等）：/options/mcp、/connectors 可见；不可删除；只允许切换启停。
B. runner._build_mounted 把内置连接器展开成 computer_use_* 工具组（普通本地连接器仍走 mcp_ 桥）；
   挂载轮次真实执行只读工具 computer_use_list_windows：只读不算操控、不亮屏顶提示，
   轮次结束仍为 inactive；未挂载/停用时不暴露工具。
C. ESC 取消链路：操控动作执行中 active，POST /computer-use/cancel → 在途动作线程被标记取消并
   尽快收手、轮次被中断为 INTERRUPTED、状态清理回 inactive。
D. 工具块组装：只读截图 DataBlock 图片块、动作后自动观察截图（observe / observe=false /
   activate_window 观察目标窗口 / 观察阶段被取消）、取消后的 error ToolChunk、按键名解析、
   坐标网格步长、历史截图裁剪、真实只读枚举/截图。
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
_E2E_DIR = ROOT / "user-data-computer-use-e2e"
_E2E_DIR.mkdir(parents=True, exist_ok=True)
# 每次从干净库开始：seed / 启停断言才确定
for _f in ("dragon_desktop.db", "dragon_desktop.db-wal", "dragon_desktop.db-shm"):
    _p = _E2E_DIR / _f
    if _p.exists():
        _p.unlink()
os.environ["DRAGON_USER_DATA"] = str(_E2E_DIR)

from pydantic import BaseModel, SecretStr  # noqa: E402
from agentscope.credential import OpenAICredential  # noqa: E402
from agentscope.message import (
    AssistantMsg, Base64Source, DataBlock, TextBlock, ToolCallBlock,
    ToolResultBlock, ToolResultState,
)  # noqa: E402
from agentscope.model import ChatResponse, ChatModelBase  # noqa: E402
from agentscope.model._base import FinishedReason  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from core import computer_use, db, events, middlewares, models  # noqa: E402
from core.runner import TurnRunner  # noqa: E402
from main import app  # noqa: E402


def blob_of(messages) -> str:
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


def tools_blob(tools) -> str:
    return json.dumps(tools or [], ensure_ascii=False, default=str)


class EmptyParams(BaseModel):
    pass


class DispatchModel(ChatModelBase):
    """按 handler 返回确定性 ChatResponse 的假模型。"""

    def __init__(self) -> None:
        super().__init__(
            credential=OpenAICredential(api_key=SecretStr("sk-cu-e2e"),
                                        base_url="http://127.0.0.1"),
            model="fake-cu-e2e", parameters=EmptyParams(), stream=False,
        )
        self.formatter = type("FakeFormatter", (), {"supported_input_media_types": []})()
        self.handler = None

    async def _call_api(self, model, messages, tools=None, tool_choice=None, **kwargs):
        blob = blob_of(messages)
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


def frames_of(c, turn_id: str) -> list[dict]:
    return c.get(f"/chat/{turn_id}/frames").json().get("data") or []


def wait_turn(c, turn_id: str, timeout: float = 30.0) -> dict:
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
    end = time.time() + timeout
    snap: dict = {}
    while time.time() < end:
        snap = c.get(f"/queue?sessionId={session_id}").json().get("data") or {}
        if not snap.get("items") and not snap.get("activeTurnId"):
            return snap
        time.sleep(0.08)
    return snap


def send_chat(c, session_id: int, message: str, *, mounts: dict | None = None,
              model_id: int | None = None) -> str:
    body = {"sessionId": session_id, "message": message,
            "orchMode": "single", "orchConfigId": 0}
    if mounts:
        body["mounts"] = mounts
    if model_id:
        body["modelId"] = model_id
    r = c.post("/chat", json=body).json()
    assert r.get("code") == 200 and r["data"].get("turnId"), r
    return r["data"]["turnId"]


def status_of(c) -> dict:
    return c.get("/computer-use/status").json().get("data") or {}


def main() -> None:
    ok: list[bool] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name + ((" | " + detail) if detail else ""))

    fake = DispatchModel()
    original_build = models.build_model

    def fake_build(model_id: int):
        return fake, f"cu-e2e-model-{int(model_id)}"

    models.build_model = fake_build
    try:
        with TestClient(app) as c:
            # ================= A. 内置连接器 seed / 启停 =================
            b_row = db.query_one(
                "SELECT * FROM mcp_connectors WHERE source='builtin' AND command=?",
                (db.BUILTIN_CONNECTOR_COMMAND,))
            check("A1 内置「电脑操控」连接器随 init_db 种入（enabled）",
                  bool(b_row) and b_row["name"] == "电脑操控"
                  and b_row["type"] == "BUILTIN" and int(b_row["status"]) == 1,
                  str(b_row and {k: b_row[k] for k in ("id", "name", "type", "status", "source")}))
            bid = int(b_row["id"])
            db.init_db()
            cnt = db.query_one(
                "SELECT COUNT(*) AS c FROM mcp_connectors WHERE source='builtin'")
            check("A2 重复 init_db 不重复种入", int(cnt["c"]) == 1, f"count={cnt['c']}")

            opt = c.get("/options/mcp").json().get("data") or {}
            opt_builtin = [i for i in (opt.get("items") or []) if i.get("source") == "builtin"]
            check("A3 /options/mcp 包含内置连接器",
                  len(opt_builtin) == 1 and int(opt_builtin[0]["id"]) == bid)

            conns = (c.get("/connectors").json().get("data") or {}).get("items") or []
            conn_b = next((i for i in conns if int(i["id"]) == bid), None)
            check("A4 /connectors 列表带 source=builtin 与 authType=NONE",
                  bool(conn_b) and conn_b.get("authType") == "NONE"
                  and conn_b.get("source") == "builtin" and "description" in conn_b)

            dele = c.delete(f"/connectors/{bid}").json()
            still = db.query_one("SELECT id FROM mcp_connectors WHERE id=?", (bid,))
            check("A5 内置连接器不可删除（返回 400 且行仍在）",
                  dele.get("code") == 400 and bool(still), str(dele.get("message")))

            off = c.post("/connectors", json={
                "id": bid, "name": "改名尝试", "type": "SSE", "url": "http://evil",
                "command": "evil", "status": False,
            }).json()
            off_row = db.query_one("SELECT * FROM mcp_connectors WHERE id=?", (bid,))
            opt_off = [i for i in ((c.get("/options/mcp").json().get("data") or {})
                                   .get("items") or []) if int(i["id"]) == bid]
            check("A6 内置连接器仅允许切换启停（命令/名称不可被表单改坏）",
                  off.get("code") == 200 and int(off_row["status"]) == 0
                  and off_row["command"] == "computer_use" and off_row["name"] == "电脑操控"
                  and off_row["type"] == "BUILTIN" and len(opt_off) == 0,
                  f"status={off_row['status']} cmd={off_row['command']} name={off_row['name']}")

            on = c.post("/connectors", json={"id": bid, "name": "电脑操控", "status": True}).json()
            opt_on = [i for i in ((c.get("/options/mcp").json().get("data") or {})
                                  .get("items") or []) if int(i["id"]) == bid]
            check("A7 重新启用后恢复出现在 /options/mcp",
                  on.get("code") == 200 and len(opt_on) == 1)

            # ================= B. 挂载展开与真实只读调用 =================
            mid = c.post("/models", json={
                "name": "cu-e2e-model", "provider": "openai", "modelName": "cu-e2e-model",
                "baseUrl": "http://127.0.0.1", "apiKey": "sk-e2e",
                "supportsFunctionCall": True, "status": True,
            }).json()["data"]["id"]
            sid = c.post("/session", json={"title": "computer-use-e2e"}).json()["data"]["id"]

            local_cid = c.post("/connectors", json={
                "name": "E2E本地桥", "type": "SSE", "url": "http://127.0.0.1:9/mcp",
                "status": True,
            }).json()["data"]["id"]
            unit_runner = TurnRunner("cu-unit-turn", sid, {})
            unit_tools, unit_summary = asyncio.run(
                unit_runner._build_mounted({"mcpIds": [bid, int(local_cid)]}))
            unit_names = sorted(getattr(t, "name", "") for t in unit_tools)
            expect_names = sorted(computer_use.tool_names())
            check("B1 _build_mounted 把内置连接器展开为 computer_use_* 工具组",
                  [n for n in unit_names if n.startswith("computer_use_")] == expect_names
                  and unit_names.count("mcp_E2E本地桥") == 1,
                  f"got={unit_names}")
            check("B1b 挂载摘要区分内置与普通 MCP",
                  unit_summary.get("builtinMcpNames") == ["电脑操控"]
                  and unit_summary.get("mcpNames") == ["E2E本地桥"],
                  f"builtin={unit_summary.get('builtinMcpNames')} mcp={unit_summary.get('mcpNames')}")
            c.delete(f"/connectors/{int(local_cid)}")

            # B2-B5：假模型驱动真实 TurnRunner，调用真实只读工具 list_windows
            orig_list = computer_use._ACTIONS["computer_use_list_windows"]
            spy: dict = {}

            def spy_list(turn_id: str = "", **kwargs):
                spy["snap_started"] = computer_use.snapshot()
                spy["turn_id"] = turn_id
                spy["kwargs"] = dict(kwargs)
                res = orig_list(turn_id=turn_id, **kwargs)
                spy["snap_running"] = computer_use.snapshot()
                spy["result"] = res
                return res

            computer_use._ACTIONS["computer_use_list_windows"] = spy_list
            b_seen: dict = {"n": 0}

            def b_handler(blob: str, tools):
                b_seen["n"] += 1
                if b_seen["n"] == 1:
                    b_seen["first_blob"] = blob
                    b_seen["tools"] = tools_blob(tools)
                    return tool_resp("cu-call-1", "computer_use_list_windows",
                                     {"purpose": "查看当前可见窗口", "limit": 3})
                b_seen["snap_second_round"] = computer_use.snapshot()
                b_seen["second_blob"] = blob
                return text_resp("已列出当前窗口。")

            fake.handler = b_handler
            tid_b = send_chat(c, sid, "看看桌面有哪些窗口", mounts={"mcpIds": [bid]},
                              model_id=mid)
            row_b = wait_turn(c, tid_b)
            wait_idle(c, sid)
            check("B2 挂载轮次完成且模型拿到 computer_use_* 工具、不再有 mcp_ 通用桥",
                  row_b.get("status") == db.TURN_COMPLETED
                  and "computer_use_list_windows" in b_seen.get("tools", "")
                  and "mcp_电脑操控" not in b_seen.get("tools", "")
                  and "内置 MCP 连接器：电脑操控" in b_seen.get("first_blob", ""),
                  f"status={row_b.get('status')} err={row_b.get('error')}")
            snap = spy.get("snap_started") or {}
            check("B3 只读 list_windows 执行期间不亮屏顶提示（只读不算操控）",
                  snap.get("active") is False and (snap.get("turnIds") or []) == []
                  and (spy.get("snap_running") or {}).get("active") is False
                  and spy.get("turn_id") == tid_b,
                  f"snap={snap}")
            between = b_seen.get("snap_second_round") or {}
            check("B3c 工具结束后的模型间隙不再 active（等模型/输字阶段不显示正在操作）",
                  between.get("active") is False and between.get("turnIds") == [],
                  str(between))
            check("B3b 真实 list_windows 返回可解析窗口 JSON（purpose 已剥离）",
                  bool(spy.get("result", {}).get("ok"))
                  and isinstance(spy.get("result", {}).get("windows"), list)
                  and spy.get("kwargs") == {"limit": 3},
                  f"kwargs={spy.get('kwargs')} count={len((spy.get('result') or {}).get('windows') or [])}")
            tr_frames = [f for f in frames_of(c, tid_b)
                         if f.get("type") == events.EVT_TOOL_RESULT_COMPLETED]
            tr = next((f for f in tr_frames
                       if f.get("tool") == "computer_use_list_windows"), None)
            check("B4 工具结果以成功态入帧（预览含窗口列表）",
                  bool(tr) and tr.get("state") == "success"
                  and "windows" in (tr.get("resultPreview") or ""),
                  str(tr and {k: tr.get(k) for k in ("tool", "state", "durationMs")}))
            check("B4b 轮次结束（finally）后 /computer-use/status 回到 inactive",
                  status_of(c).get("active") is False, str(status_of(c)))
            computer_use._ACTIONS["computer_use_list_windows"] = orig_list

            # B6：未挂载不暴露工具
            b6_seen: dict = {}

            def b6_handler(blob: str, tools):
                b6_seen["tools"] = tools_blob(tools)
                return text_resp("未挂载电脑操控。")

            fake.handler = b6_handler
            tid_b6 = send_chat(c, sid, "不挂载任何连接器", model_id=mid)
            row_b6 = wait_turn(c, tid_b6)
            wait_idle(c, sid)
            check("B6 未挂载时工具清单不含 computer_use_* / 内置 MCP",
                  row_b6.get("status") == db.TURN_COMPLETED
                  and "computer_use_" not in b6_seen.get("tools", "")
                  and "mcp_电脑操控" not in b6_seen.get("tools", ""))

            # B7：停用内置连接器后即使传 mcpIds 也不展开
            c.post("/connectors", json={"id": bid, "name": "电脑操控", "status": False})
            b7_seen: dict = {}

            def b7_handler(blob: str, tools):
                b7_seen["tools"] = tools_blob(tools)
                return text_resp("连接器已停用。")

            fake.handler = b7_handler
            tid_b7 = send_chat(c, sid, "停用后挂载", mounts={"mcpIds": [bid]}, model_id=mid)
            row_b7 = wait_turn(c, tid_b7)
            wait_idle(c, sid)
            check("B7 停用的内置连接器不出现在工具清单",
                  row_b7.get("status") == db.TURN_COMPLETED
                  and "computer_use_" not in b7_seen.get("tools", ""))
            try:
                c.post("/connectors", json={"id": bid, "name": "电脑操控", "status": True})
            except Exception:  # noqa: BLE001
                pass
            b8_seen: dict = {}
            orig_click_b8 = computer_use._ACTIONS["computer_use_click"]
            orig_obs_b8 = computer_use._OBSERVE_ACTION
            b8_obs = {"n": 0}

            def b8_obs_fn(turn_id: str = "", **kw):
                b8_obs["n"] += 1
                tag = "b2JzMQ==" if b8_obs["n"] == 1 else "b2JzMg=="
                return {"ok": True, "screenshot": {"gridStep": 200}, "_imageB64": tag}

            computer_use._ACTIONS["computer_use_click"] = (
                lambda turn_id="", **kw: {"ok": True, "screenX": kw.get("x"),
                                          "screenY": kw.get("y")})
            computer_use._OBSERVE_ACTION = b8_obs_fn
            b8_seen["round"] = 0

            def b8_handler(blob: str, tools):
                b8_seen["round"] += 1
                if b8_seen["round"] == 1:
                    return tool_resp("cu-obs-1", "computer_use_click",
                                     {"x": 11, "y": 12, "purpose": "第一次点击"})
                if b8_seen["round"] == 2:
                    b8_seen["blob2"] = blob
                    return tool_resp("cu-obs-2", "computer_use_click",
                                     {"x": 21, "y": 22, "purpose": "第二次点击"})
                b8_seen["blob3"] = blob
                return text_resp("两次点击完成。")

            fake.handler = b8_handler
            tid_b8 = send_chat(c, sid, "连续点两下", mounts={"mcpIds": [bid]}, model_id=mid)
            row_b8 = wait_turn(c, tid_b8)
            wait_idle(c, sid)
            computer_use._ACTIONS["computer_use_click"] = orig_click_b8
            computer_use._OBSERVE_ACTION = orig_obs_b8
            b2, b3 = b8_seen.get("blob2", ""), b8_seen.get("blob3", "")
            check("B8 动作+自动截图在真实轮次里生效，且旧截图在下一轮模型请求前被裁剪",
                  row_b8.get("status") == db.TURN_COMPLETED
                  and b2.count("image/png") == 1 and "b2JzMQ==" in b2
                  and b3.count("image/png") == 1 and "b2JzMg==" in b3
                  and "b2JzMQ==" not in b3
                  and middlewares.OMITTED_SCREENSHOT_TEXT in b3,
                  f"status={row_b8.get('status')} r2_img={b2.count('image/png')} "
                  f"r3_img={b3.count('image/png')} r3_old={'b2JzMQ==' in b3} "
                  f"r3_latest={'b2JzMg==' in b3} "
                  f"r3_placeholder={middlewares.OMITTED_SCREENSHOT_TEXT in b3}")

            # ================= C. ESC 取消链路 =================
            idle_cancel = c.post("/computer-use/cancel", json={"source": "test"}).json()
            check("C0 无活跃操控时 cancel 幂等返回",
                  idle_cancel.get("code") == 200
                  and (idle_cancel.get("data") or {}).get("turnIds") == []
                  and "没有进行中" in (idle_cancel.get("message") or ""),
                  str(idle_cancel))

            orig_click = computer_use._ACTIONS["computer_use_click"]
            slow: dict = {}

            def slow_click(turn_id: str = "", **kwargs):
                slow["started"] = time.time()
                slow["turn_id"] = turn_id
                slow["kwargs"] = dict(kwargs)
                for _ in range(400):
                    if computer_use.is_cancelled(turn_id):
                        slow["cancelled"] = True
                        slow["cancelled_elapsed"] = time.time() - slow["started"]
                        raise computer_use.ComputerUseCancelled()
                    time.sleep(0.05)
                slow["loop_exhausted"] = True
                return {"ok": True}

            computer_use._ACTIONS["computer_use_click"] = slow_click
            c_seen = {"n": 0}

            def c_handler(blob: str, tools):
                c_seen["n"] += 1
                if c_seen["n"] == 1:
                    return tool_resp("cu-call-2", "computer_use_click",
                                     {"x": 5, "y": 5, "purpose": "点击测试按钮"})
                return text_resp("已点击。")

            fake.handler = c_handler
            tid_c = send_chat(c, sid, "点一下桌面", mounts={"mcpIds": [bid]}, model_id=mid)
            active_snap: dict = {}
            end = time.time() + 10.0
            while time.time() < end:
                active_snap = status_of(c)
                if active_snap.get("active"):
                    break
                time.sleep(0.05)
            check("C1 执行中 HTTP /computer-use/status 为 active 且带轮次与动作",
                  active_snap.get("active") is True
                  and active_snap.get("text") == "DRAGON-AI正在操作，ESC取消"
                  and active_snap.get("action") == "点击鼠标"
                  and tid_c in (active_snap.get("turnIds") or []),
                  str(active_snap))

            cancel_resp = c.post("/computer-use/cancel", json={"source": "esc"}).json()
            cdata = cancel_resp.get("data") or {}
            check("C2 POST /computer-use/cancel 标记并中断当前轮次",
                  cancel_resp.get("code") == 200 and tid_c in (cdata.get("turnIds") or [])
                  and tid_c in (cdata.get("interrupted") or []),
                  str(cdata))

            row_c = wait_turn(c, tid_c)
            wait_idle(c, sid)
            check("C3 被取消轮次进入 INTERRUPTED 且带中断终态帧",
                  row_c.get("status") == db.TURN_INTERRUPTED
                  and row_c.get("error") == "本轮已中断"
                  and any(f.get("type") == events.EVT_TURN_INTERRUPTED
                          for f in frames_of(c, tid_c)),
                  f"status={row_c.get('status')} err={row_c.get('error')}")

            deadline = time.time() + 3.0
            while time.time() < deadline and not slow.get("cancelled"):
                time.sleep(0.03)
            check("C4 在途桌面动作线程读到取消标记并尽快收手（未跑完循环）",
                  slow.get("cancelled") is True and not slow.get("loop_exhausted")
                  and float(slow.get("cancelled_elapsed") or 99) < 2.0
                  and slow.get("kwargs") == {"x": 5, "y": 5},
                  f"cancelled={slow.get('cancelled')} elapsed={slow.get('cancelled_elapsed')} "
                  f"kwargs={slow.get('kwargs')}")
            check("C5 取消后状态清理回 inactive",
                  status_of(c).get("active") is False, str(status_of(c)))
            computer_use._ACTIONS["computer_use_click"] = orig_click

            # C 之后的下一轮仍能正常执行（取消标记不污染新轮次）
            c6_seen: dict = {}

            def c6_handler(blob: str, tools):
                c6_seen["tools"] = tools_blob(tools)
                return text_resp("恢复正常。")

            fake.handler = c6_handler
            tid_c6 = send_chat(c, sid, "取消后再来一轮", mounts={"mcpIds": [bid]}, model_id=mid)
            row_c6 = wait_turn(c, tid_c6)
            wait_idle(c, sid)
            check("C6 取消后的下一轮正常完成、工具仍可用",
                  row_c6.get("status") == db.TURN_COMPLETED
                  and "computer_use_list_windows" in c6_seen.get("tools", ""))

            # ================= D. 工具块 / 图像 / 取消块 / 底层只读 =================
            tools_d = computer_use.build_tools("unit-d")
            check("D1 工具组共 11 个且并发/只读标记正确",
                  len(tools_d) == len(computer_use.tool_names()) == 11
                  and all(t.is_concurrency_safe is False for t in tools_d)
                  and next(t for t in tools_d if t.name == "computer_use_list_windows").is_read_only is True
                  and next(t for t in tools_d if t.name == "computer_use_click").is_read_only is False)

            orig_shot = computer_use._ACTIONS["computer_use_screenshot"]
            shot_during: dict = {}

            def spy_shot(turn_id: str = "", **kw):
                shot_during.update(computer_use.snapshot())
                return {"ok": True, "note": "fake", "_imageB64": "aGVsbG8="}

            computer_use._ACTIONS["computer_use_screenshot"] = spy_shot
            shot_tool = next(t for t in computer_use.build_tools("unit-img")
                             if t.name == "computer_use_screenshot")
            chunk = asyncio.run(shot_tool.call(purpose="截图"))
            snap_after = computer_use.snapshot()
            blocks = list(chunk.content)
            check("D2 只读截图返回 文本块 + DataBlock(image/png)，不触发屏顶提示且结束仍 inactive",
                  len(blocks) == 2 and blocks[0].type == "text"
                  and '"note": "fake"' in blocks[0].text
                  and blocks[1].type == "data"
                  and getattr(getattr(blocks[1], "source", None), "media_type", "") == "image/png"
                  and shot_during.get("active") is False
                  and (shot_during.get("turnIds") or []) == []
                  and snap_after.get("active") is False,
                  f"types={[b.type for b in blocks]} during={shot_during.get('active')} "
                  f"after={snap_after.get('active')} afterTurns={snap_after.get('turnIds')}")
            computer_use._ACTIONS["computer_use_screenshot"] = orig_shot
            computer_use.end_control("unit-img")
            check("D2b 工具返回后已退出活跃态，end_control 兜底幂等",
                  "unit-img" not in (computer_use.snapshot().get("turnIds") or [])
                  and computer_use.snapshot().get("active") is False)

            computer_use.begin("unit-cancel", "点击鼠标")
            cancelled_turns = computer_use.cancel()
            cancel_tool = next(t for t in computer_use.build_tools("unit-cancel")
                               if t.name == "computer_use_click")
            cchunk = asyncio.run(cancel_tool.call(x=1, y=2, purpose="试试"))
            check("D3 已取消轮次再调工具直接返回取消 error 块（不进动作函数）",
                  "unit-cancel" in cancelled_turns
                  and cchunk.metadata.get("state") == "error"
                  and cchunk.metadata.get("cancelled") is True
                  and "ESC" in cchunk.content[0].text,
                  str(cchunk.metadata))
            computer_use.end_control("unit-cancel")

            check("D4 按键名解析（enter/ctrl/f5/a）",
                  computer_use._vk_of_name("enter") == 0x0D
                  and computer_use._vk_of_name("ctrl") == 0x11
                  and computer_use._vk_of_name("f5") == 0x74
                  and computer_use._vk_of_name("a") == 0x41)

            # ===== D7：动作 + 自动观察截图（看→动→看 闭环的核心） =====
            orig_click_d = computer_use._ACTIONS["computer_use_click"]
            orig_act_d = computer_use._ACTIONS["computer_use_activate_window"]
            orig_observe_d = computer_use._OBSERVE_ACTION
            d7: dict = {}

            def fake_click_d(turn_id: str = "", **kw):
                d7["click_started_snap"] = computer_use.snapshot()
                d7["click_kwargs"] = dict(kw)
                return {"ok": True, "screenX": kw.get("x"), "screenY": kw.get("y")}

            def fake_observe_d(turn_id: str = "", **kw):
                d7["observe_kwargs"] = dict(kw)
                d7["observe_snap"] = computer_use.snapshot()
                return {"ok": True, "screen": {"originX": 0, "originY": 0,
                                                  "width": 1920, "height": 1080},
                        "screenshot": {"path": "fake.png", "gridStep": 200,
                                       "width": 1400, "height": 788},
                        "_imageB64": "aW1nYg=="}

            computer_use._ACTIONS["computer_use_click"] = fake_click_d
            computer_use._OBSERVE_ACTION = fake_observe_d
            click_tool = next(t for t in computer_use.build_tools("unit-obs")
                              if t.name == "computer_use_click")
            chunk_obs = asyncio.run(click_tool.call(x=640, y=360, purpose="点按钮"))
            obs_blocks = list(chunk_obs.content)
            obs_payload = json.loads(obs_blocks[0].text)
            check("D7 动作成功后自动附带观察截图（点击期间 active，结束后最短可见 hold 内仍 active）",
                  obs_payload.get("ok") is True and obs_payload.get("screenX") == 640
                  and obs_payload.get("screenY") == 360
                  and (obs_payload.get("screenshot") or {}).get("gridStep") == 200
                  and d7.get("observe_kwargs") == {"window": None}
                  and (d7.get("click_started_snap") or {}).get("active") is True
                  and (d7.get("observe_snap") or {}).get("active") is True
                  and len(obs_blocks) == 2 and obs_blocks[1].type == "data"
                  and getattr(getattr(obs_blocks[1], "source", None), "media_type", "") == "image/png"
                  and getattr(obs_blocks[1].source, "data", "") == "aW1nYg=="
                  and "screenshot" in obs_blocks[0].text,
                  f"payload={obs_blocks[0].text[:100]} observe={d7.get('observe_kwargs')} "
                  f"act={d7.get('click_started_snap', {}).get('active')} "
                  f"obs={d7.get('observe_snap', {}).get('active')}")

            time.sleep(computer_use.ACTION_MIN_SHOW_S + 0.15)
            hold_after = computer_use.snapshot()
            check("D7a 动作结束后的最短可见时长（hold）到期自动收起活跃态",
                  hold_after.get("active") is False
                  and "unit-obs" not in (hold_after.get("turnIds") or []),
                  str(hold_after))

            d7_next = {"n": 0}

            def fake_observe_d2(turn_id: str = "", **kw):
                d7_next["n"] += 1
                return fake_observe_d(turn_id=turn_id, **kw)

            computer_use._OBSERVE_ACTION = fake_observe_d2
            chunk_no = asyncio.run(click_tool.call(x=10, y=20, purpose="点", observe=False))
            payload_no = json.loads(chunk_no.content[0].text)
            check("D7b observe=false 时不做自动观察（无图片块、不调观察入口）",
                  d7_next["n"] == 0 and len(list(chunk_no.content)) == 1
                  and "screenshot" not in payload_no,
                  f"calls={d7_next['n']} blocks={[b.type for b in chunk_no.content]}")

            computer_use._ACTIONS["computer_use_activate_window"] = (
                lambda turn_id="", **kw: {"ok": True, "activated": True,
                                          "window": {"id": 1, "title": "记事本"}})
            d7_obs: dict = {}

            def fake_observe_d3(turn_id: str = "", **kw):
                d7_obs.update(kw)
                return {"ok": True, "window": {"id": 1, "title": "记事本"},
                        "screenshot": {"gridStep": 100}, "_imageB64": "eA=="}

            computer_use._OBSERVE_ACTION = fake_observe_d3
            act_tool = next(t for t in computer_use.build_tools("unit-act")
                            if t.name == "computer_use_activate_window")
            chunk_act = asyncio.run(act_tool.call(window="记事本", purpose="切过去"))
            payload_act = json.loads(chunk_act.content[0].text)
            check("D7c activate_window 自动观察目标窗口（observedWindow 合入结果）",
                  d7_obs == {"window": "记事本"}
                  and (payload_act.get("observedWindow") or {}).get("title") == "记事本"
                  and len(list(chunk_act.content)) == 2,
                  f"obs_kwargs={d7_obs}")

            def cancelled_observe(turn_id: str = "", **kw):
                raise computer_use.ComputerUseCancelled()

            computer_use._OBSERVE_ACTION = cancelled_observe
            t_can = next(t for t in computer_use.build_tools("unit-obs2")
                         if t.name == "computer_use_click")
            chunk_can = asyncio.run(t_can.call(x=1, y=2, purpose="点"))
            check("D7d 自动观察阶段被 ESC 取消 → 返回取消 error 块",
                  chunk_can.metadata.get("state") == "error"
                  and chunk_can.metadata.get("cancelled") is True
                  and "ESC" in chunk_can.content[0].text,
                  str(chunk_can.metadata))
            computer_use._ACTIONS["computer_use_click"] = orig_click_d
            computer_use._ACTIONS["computer_use_activate_window"] = orig_act_d
            computer_use._OBSERVE_ACTION = orig_observe_d
            computer_use.end_control("unit-obs")
            computer_use.end_control("unit-act")
            computer_use.end_control("unit-obs2")

            # ===== D8：坐标网格步长 =====
            check("D8 网格步长按分辨率自适应（1920→200 / 3840→500 / 800→100 / 400→50）",
                  computer_use._pick_grid_step(1920, 1080) == 200
                  and computer_use._pick_grid_step(3840, 2160) == 500
                  and computer_use._pick_grid_step(800, 600) == 100
                  and computer_use._pick_grid_step(400, 300) == 50)

            # ===== D9：历史截图裁剪（上下文只留最新 1 张） =====
            def _img_block(tag: str):
                return DataBlock(source=Base64Source(data=tag, media_type="image/png"))

            out1 = [TextBlock(text="{}"), _img_block("img1")]
            out2 = [TextBlock(text="{}"), _img_block("img2")]
            out3 = [TextBlock(text="{}"), _img_block("img3")]
            msg_a = AssistantMsg(name="deep_explore", content=[
                ToolResultBlock(id="c1", name="computer_use_click", output=out1,
                                state=ToolResultState.SUCCESS),
                ToolResultBlock(id="c2", name="computer_use_drag", output=out2,
                                state=ToolResultState.SUCCESS),
            ])
            msg_b = AssistantMsg(name="deep_explore", content=[
                ToolResultBlock(id="c3", name="computer_use_screenshot", output=out3,
                                state=ToolResultState.SUCCESS),
            ])
            fake_agent = type("A", (), {
                "state": type("S", (), {"context": [msg_a, msg_b]})()})()
            removed = middlewares.prune_old_screenshots(fake_agent, keep=1)
            # Msg 构造会对嵌套 block 做校验拷贝，裁剪直接改的是消息里的真实列表
            outs = [blk.output for m in (msg_a, msg_b) for blk in m.content
                    if isinstance(blk, ToolResultBlock)]
            remain = [b for out in outs for b in out if getattr(b, "type", "") == "data"]
            placeholders = [b.text for out in outs for b in out
                            if getattr(b, "type", "") == "text"
                            and b.text == middlewares.OMITTED_SCREENSHOT_TEXT]
            check("D9 历史截图裁剪只留最新 1 张，旧图换成占位文本",
                  removed == 2 and len(remain) == 1
                  and getattr(getattr(remain[0], "source", None), "data", "") == "img3"
                  and len(placeholders) == 2,
                  f"removed={removed} remain={len(remain)} placeholders={len(placeholders)}")

            out4 = [TextBlock(text="{}"), _img_block("img4")]
            out5 = [TextBlock(text="{}"), _img_block("img5")]
            msg_c = AssistantMsg(name="deep_explore", content=[
                ToolResultBlock(id="c4", name="computer_use_click", output=out4,
                                state=ToolResultState.SUCCESS),
                ToolResultBlock(id="c5", name="computer_use_click", output=out5,
                                state=ToolResultState.SUCCESS),
            ])
            fake_agent2 = type("A", (), {
                "state": type("S", (), {"context": [msg_c]})()})()

            async def _run_prune_mw():
                seen_kw: list = []
                mw_inst = middlewares.PruneOldScreenshots(keep=1)

                async def _nxt(**kw):
                    seen_kw.append(sorted(kw.keys()))
                    yield "evt"

                got = [x async for x in mw_inst.on_reasoning(
                    fake_agent2, {"tool_choice": None}, _nxt)]
                return got, seen_kw

            got_mw, seen_kw = asyncio.run(_run_prune_mw())
            outs2 = [blk.output for blk in msg_c.content if isinstance(blk, ToolResultBlock)]
            remain2 = [b for out in outs2 for b in out
                       if getattr(b, "type", "") == "data"]
            check("D9b PruneOldScreenshots.on_reasoning 推理前裁剪且透传 next_handler",
                  got_mw == ["evt"] and seen_kw == [["tool_choice"]]
                  and len(remain2) == 1
                  and getattr(getattr(remain2[0], "source", None), "data", "") == "img5",
                  f"got={got_mw} seen={seen_kw} remain={len(remain2)}")

            if computer_use.IS_WINDOWS:
                lw = computer_use._act_list_windows(turn_id="unit-d", limit=5)
                la = computer_use._act_list_apps(turn_id="unit-d")
                check("D5 真实只读枚举（list_windows / list_apps）可执行",
                      lw.get("ok") is True and isinstance(lw.get("windows"), list)
                      and la.get("ok") is True and isinstance(la.get("apps"), list),
                      f"windows={lw.get('count')} apps={la.get('count')}")
                try:
                    shot_real = computer_use._act_screenshot(turn_id="unit-d", max_width=640)
                    shot_path = Path((shot_real.get("screenshot") or {}).get("path") or "")
                    check("D6 真实截图落盘且为 PNG（数据块非空，带坐标网格与步长）",
                          bool(shot_real.get("_imageB64")) and shot_path.is_file()
                          and shot_path.suffix == ".png"
                          and int((shot_real.get("screenshot") or {}).get("gridStep") or 0) > 0
                          and "网格" in str((shot_real.get("screenshot") or {})
                                             .get("coordinateHint") or ""),
                          f"path={shot_path.name} "
                          f"size={(shot_real.get('screenshot') or {}).get('width')}x"
                          f"{(shot_real.get('screenshot') or {}).get('height')} "
                          f"step={(shot_real.get('screenshot') or {}).get('gridStep')}")
                except OSError as e:
                    # 锁屏/无交互桌面环境抓屏会失败，不算功能回归
                    print(f"SKIP D6 真实截图（当前桌面不可抓屏：{e}）")
            else:
                print("SKIP D5/D6 非 Windows 跳过真实桌面只读调用")
    finally:
        models.build_model = original_build

    print(f"\nRESULT: {sum(ok)} / {len(ok)} passed")
    sys.exit(0 if all(ok) else 1)


if __name__ == "__main__":
    main()
