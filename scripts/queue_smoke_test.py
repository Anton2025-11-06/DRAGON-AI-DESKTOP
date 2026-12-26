# -*- coding: utf-8 -*-
"""连续发送对话队列 + agentscope reminder 会话引导的真实链路冒烟。

用一个可编排的假模型制造「轮次运行中」的时间窗：
第一次推理慢返回并触发工具调用，第二次推理前 GuidanceMiddleware 会 drain
引导 inbox 并把 <system-reminder> HintBlock 注入 agent.state.context，
模型收到的 messages 里必须能观察到引导文本。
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
os.environ["DRAGON_USER_DATA"] = str(ROOT / "user-data-queue-smoke")

from pydantic import BaseModel, SecretStr  # noqa: E402
from agentscope.credential import OpenAICredential  # noqa: E402
from agentscope.message import TextBlock, ToolCallBlock  # noqa: E402
from agentscope.model import ChatResponse, ChatModelBase  # noqa: E402
from agentscope.model._base import FinishedReason  # noqa: E402

from core import db, models  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402

GUIDANCE_MARK = "QUEUE_GUIDANCE_MARK"


class EmptyParams(BaseModel):
    pass


class RecordingModel(ChatModelBase):
    def __init__(self) -> None:
        super().__init__(
            credential=OpenAICredential(api_key=SecretStr("sk-queue"),
                                        base_url="http://127.0.0.1"),
            model="fake-queue-harness", parameters=EmptyParams(), stream=False,
        )
        self.calls = 0
        self.fail_next = False
        self.seen_guidance: list[bool] = []
        self.formatter = type("FakeFormatter", (), {"supported_input_media_types": []})()

    async def _call_api(self, model, messages, tools=None, tool_choice=None, **kwargs):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("queue smoke forced failure")
        self.calls += 1
        blob = json.dumps(messages, ensure_ascii=False, default=str)
        self.seen_guidance.append(GUIDANCE_MARK in blob)
        if GUIDANCE_MARK in blob:
            i = blob.find(GUIDANCE_MARK)
            print(f"  [model call #{self.calls}] context: ...{blob[max(0, i - 90):i + 60]}...")
        if self.calls % 2 == 1:
            await asyncio.sleep(1.2)  # 留出「运行中」窗口给排队/编辑/引导操作
            return ChatResponse(
                content=[ToolCallBlock(
                    id=f"call_q_{self.calls}", name="Bash",
                    input=json.dumps({"command": "echo QUEUE_OK",
                                      "description": "队列冒烟验证",
                                      "purpose": "验证队列轮次执行"},
                                     ensure_ascii=False))],
                is_last=True, finished_reason=FinishedReason.COMPLETED,
            )
        return ChatResponse(
            content=[TextBlock(text="queue turn completed")],
            is_last=True, finished_reason=FinishedReason.COMPLETED,
        )


def frames_of(c, turn_id: str) -> list[dict]:
    out = []
    resp = c.get(f"/chat/{turn_id}/frames")
    for f in resp.json().get("data") or []:
        out.append(f)
    return out


def wait_done(c, turn_id: str, timeout: float = 25.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        row = db.turn_row(turn_id)
        if row and row["status"] in db.TERMINAL_STATUSES:
            return True
        time.sleep(0.15)
    return False


def main() -> None:
    ok = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name + ((" | " + detail) if detail else ""))

    with TestClient(app) as c:
        fake = RecordingModel()
        models.build_model = lambda model_id: (fake, fake.model)
        sid = c.post("/session", json={"title": "queue-smoke"}).json()["data"]["id"]

        # 首条立即启动
        first = c.post("/queue", json={"sessionId": sid, "message": "第一轮任务",
                                       "mode": "local"}).json()
        check("入队并立即启动", first.get("code") == 200 and bool(first["data"]["turnId"]),
              str(first.get("data")))
        turn1 = first["data"]["turnId"]

        # 运行中连续发送 3 条
        ids = []
        for msg in ["第二条", "第三条", f"引导内容 {GUIDANCE_MARK}"]:
            r = c.post("/queue", json={"sessionId": sid, "message": msg,
                                       "mode": "local"}).json()
            check(f"连续发送入队 {msg[:8]}", r.get("code") == 200 and
                  r["data"]["status"] == "QUEUED", str(r.get("data")))
            ids.append(r["data"]["queueId"])

        snap = c.get(f"/queue?sessionId={sid}").json()["data"]
        check("队列快照 1 运行 + 3 排队",
              len(snap["items"]) == 4 and snap["activeTurnId"] == turn1 and
              sum(1 for i in snap["items"] if i["status"] == "QUEUED") == 3,
              str([(i["status"], i["message"][:10]) for i in snap["items"]]))

        # 拖拽排序
        order = [ids[2], ids[0], ids[1]]
        r = c.post("/queue/reorder", json={"sessionId": sid, "ids": order}).json()
        got = [i["id"] for i in r["data"]["items"]
               if i["status"] == "QUEUED"]
        check("拖动更改顺序", got == order, str(got))

        # 编辑排队内容
        r = c.put(f"/queue/{ids[0]}?sessionId={sid}",
                  json={"message": "第二条（已编辑）"}).json()
        check("编辑排队对话接口", r.get("code") == 200,
              str(r.get("message")))
        edited = c.get(f"/queue?sessionId={sid}").json()["data"]["items"]
        check("编辑排队对话内容",
              any(i["id"] == ids[0] and i["message"] == "第二条（已编辑）" for i in edited),
              str([(i["id"], i["message"]) for i in edited])[:200])

        # 删除排队项
        r = c.delete(f"/queue/{ids[1]}?sessionId={sid}").json()
        edited = c.get(f"/queue?sessionId={sid}").json()["data"]["items"]
        check("删除某个排队对话",
              r.get("code") == 200 and all(i["id"] != ids[1] for i in edited),
              str([i["message"] for i in edited]))

        # 引导会话：把排队消息注入当前运行轮次的模型上下文
        r = c.post(f"/queue/{ids[2]}/guide?sessionId={sid}").json()
        check("引导会话接口", r.get("code") == 200 and r["data"]["ok"],
              str(r.get("message")))
        after = c.get(f"/queue?sessionId={sid}").json()["data"]["items"]
        check("已引导项从队列移除", all(i["id"] != ids[2] for i in after),
              str([i["message"] for i in after]))

        check("第一轮完成", wait_done(c, turn1), f"model calls={fake.calls}")
        check("模型上下文收到 reminder 注入", any(fake.seen_guidance),
              f"seen={fake.seen_guidance} calls={fake.calls}")

        frames = frames_of(c, turn1)
        nudges = [f for f in frames if f["type"] == "turn.nudge" and f.get("guidance")]
        check("turn.nudge 引导帧", bool(nudges) and GUIDANCE_MARK in str(nudges[0].get("text")),
              str([f["type"] for f in frames]))

        # 终态后自动出队下一条
        time.sleep(0.6)
        snap2 = c.get(f"/queue?sessionId={sid}").json()["data"]
        check("自动接续下一条排队消息",
              snap2["activeTurnId"] is not None and snap2["activeTurnId"] != turn1,
              str(snap2.get("activeTurnId")))
        if snap2["activeTurnId"]:
            check("第二轮完成", wait_done(c, snap2["activeTurnId"]))

        time.sleep(0.6)
        final = c.get(f"/queue?sessionId={sid}").json()["data"]
        check("队列最终清空", len(final["items"]) == 0, str(final["items"]))
        msgs = c.get(f"/session/{sid}/messages").json()["data"]
        check("两轮消息均已落库",
              sum(1 for m in msgs if m["role"] == "USER") == 2 and
              sum(1 for m in msgs if m["role"] == "ASSISTANT") == 2,
              str([(m["role"], m["status"]) for m in msgs]))

        # 失败不卡队列：上一条轮次失败后，新消息应立即执行而不是被失败项卡住排队
        sid2 = c.post("/session", json={"title": "queue-fail-smoke"}).json()["data"]["id"]
        fake.fail_next = True
        fail_item = c.post("/queue", json={"sessionId": sid2,
                                           "message": "触发失败的第一条",
                                           "mode": "local"}).json()
        check("失败用例首条启动",
              fail_item.get("code") == 200 and bool(fail_item["data"].get("turnId")),
              str(fail_item.get("data")))
        fail_turn = fail_item["data"]["turnId"]
        check("失败轮次进入终态", wait_done(c, fail_turn))
        fail_row = db.turn_row(fail_turn)
        check("失败轮次状态为 FAILED",
              bool(fail_row) and fail_row["status"] == db.TURN_FAILED,
              str(fail_row and fail_row["status"]))
        fail_snap = c.get(f"/queue?sessionId={sid2}").json()["data"]
        check("失败后队列不滞留失败项也不阻塞",
              len(fail_snap["items"]) == 0 and not fail_snap.get("blocked")
              and not fail_snap.get("waiting"), str(fail_snap))
        nxt = c.post("/queue", json={"sessionId": sid2,
                                      "message": "失败后的新内容",
                                      "mode": "local"}).json()
        check("失败后新消息立即执行不排队",
              nxt.get("code") == 200 and nxt["data"].get("status") == "RUNNING"
              and bool(nxt["data"].get("turnId")), str(nxt.get("data")))
        if nxt["data"].get("turnId"):
            check("失败后的新内容轮次完成", wait_done(c, nxt["data"]["turnId"]))
        time.sleep(0.4)
        final2 = c.get(f"/queue?sessionId={sid2}").json()["data"]
        check("失败恢复后队列清空", len(final2["items"]) == 0, str(final2["items"]))

    print(f"\nRESULT: {sum(ok)} / {len(ok)} passed")
    sys.exit(0 if all(ok) else 1)


if __name__ == "__main__":
    main()
