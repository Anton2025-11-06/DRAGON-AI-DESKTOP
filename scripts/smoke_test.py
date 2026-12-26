# -*- coding: utf-8 -*-
"""桌面端 harness 真实环境冒烟测试（无需外部 API Key）。

用确定性假模型驱动 agentscope ReAct 循环，贯穿：
SQLite 持久化 → LocalWorkspace → agentscope Agent + Toolkit + Bash 工具 →
SSE 帧协议 → trace_steps 落库 → 工具权限「每次询问」审批。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime"
sys.path.insert(0, str(RUNTIME))
os.environ["DRAGON_USER_DATA"] = str(ROOT / "user-data-smoke")

from pydantic import BaseModel, SecretStr
from agentscope.credential import OpenAICredential
from agentscope.message import TextBlock, ToolCallBlock
from agentscope.model import ChatResponse, ChatModelBase
from agentscope.model._base import FinishedReason

from core import db, models
from fastapi.testclient import TestClient
from main import app


class EmptyParams(BaseModel):
    pass


class FakeModel(ChatModelBase):
    model = "fake-desktop-harness"

    def __init__(self, call_tool: bool = True):
        super().__init__(
            credential=OpenAICredential(api_key=SecretStr("sk-smoke"),
                                        base_url="http://127.0.0.1"),
            model="fake-desktop-harness",
            parameters=EmptyParams(),
            stream=False,
        )
        self.call_tool = call_tool
        self.calls = 0
        self.formatter = type("FakeFormatter", (), {"supported_input_media_types": []})()

    async def _call_api(self, model, messages, tools=None, tool_choice=None, **kwargs):
        self.calls += 1
        if self.call_tool and self.calls == 1:
            return ChatResponse(
                content=[ToolCallBlock(
                    id="call_smoke_1", name="Bash",
                    input=json.dumps({"command": "echo SMOKE_OK",
                                      "description": "验证本地命令执行环境",
                                      "purpose": "验证内置 Python 环境可执行"},
                                     ensure_ascii=False),
                )],
                is_last=True, finished_reason=FinishedReason.COMPLETED,
            )
        return ChatResponse(
            content=[TextBlock(text="smoke completed: 本地 agentscope harness 运行正常")],
            is_last=True, finished_reason=FinishedReason.COMPLETED,
        )


def main() -> None:
    ok = []
    def check(name: str, cond: bool, detail: str = "") -> None:
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name + ((" | " + detail) if detail else ""))

    with TestClient(app) as c:
        r = c.get("/health")
        check("health", r.status_code == 200 and r.json()["data"]["status"] == "ok")

        # 1. Python / Node.js 内置执行
        r = c.post("/workspace/exec", json={"language": "python", "code": "print('PY_OK')"})
        check("exec python", r.json()["data"]["exitCode"] == 0 and "PY_OK" in r.json()["data"]["stdout"],
              str(r.json()["data"])[:120])
        r = c.post("/workspace/exec", json={"language": "node", "code": "console.log('NODE_OK')"})
        check("exec node", r.json()["data"]["exitCode"] == 0 and "NODE_OK" in r.json()["data"]["stdout"],
              str(r.json()["data"])[:120])

        # 2. 本地模型配置 / 技能 / 编排 / 定时任务 CRUD
        mid = c.post("/models", json={"name": "smoke-model", "provider": "openai",
                                      "modelName": "fake", "baseUrl": "http://127.0.0.1",
                                      "apiKey": "sk-test", "supportsFunctionCall": True}).json()["data"]["id"]
        check("model save", bool(mid))
        check("skills create", c.post("/skills", json={"code": "smoke-skill", "name": "Smoke Skill"}).status_code == 200)
        oid = c.post("/orch-agents", json={"mode": "single", "name": "Smoke Agent",
                                           "config": {"name": "Smoke Agent", "systemPrompt": "你是测试助手"}}).json()["data"]["id"]
        check("orch save", bool(oid))
        tid = c.post("/tasks", json={"name": "smoke-task", "prompt": "ping", "cron": "every:1h"}).json()["data"]["id"]
        check("task save", bool(tid))

        # 3. 注入 fake model，跑一轮完整 agentscope harness
        fake = FakeModel(call_tool=True)
        original = models.build_model
        models.build_model = lambda model_id: (fake, fake.model)
        try:
            sid = c.post("/session", json={"title": "smoke-turn"}).json()["data"]["id"]
            turn_id = c.post("/chat", json={"sessionId": sid, "message": "请验证本地 Python 环境",
                                            "modelId": mid}).json()["data"]["turnId"]
            frames = []
            for _ in range(120):
                resp = c.get(f"/chat/{turn_id}/subscribe")
                raw = resp.text
                for line in raw.splitlines():
                    if line.startswith("data: "):
                        frames.append(json.loads(line[6:]))
                if any(f["type"] in ("turn.completed", "turn.failed", "turn.interrupted")
                       for f in frames):
                    break
                time.sleep(0.25)
            types = {f["type"] for f in frames}
            check("turn.completed", "turn.completed" in types, str(types))
            check("tool.started + tool.completed",
                  "tool.started" in types and "tool.completed" in types)
            check("text.delta + turn.usage", "text.delta" in types and "turn.usage" in types)
            check("purpose title", any(f.get("purpose") == "验证内置 Python 环境可执行" for f in frames))
            check("tool result contains SMOKE_OK",
                  any("SMOKE_OK" in str(f.get("resultPreview", "")) for f in frames))
            check("trace steps persisted", len(db.query("SELECT * FROM trace_steps WHERE turn_id=?", (turn_id,))) > 0)
            msgs = c.get(f"/session/{sid}/messages").json()["data"]
            check("messages persisted", len(msgs) == 2 and msgs[1]["status"] == "COMPLETED")

            # 4. 权限「每次询问」审批链路
            c.put("/settings", json={"permissionMode": "ask"})
            fake2 = FakeModel(call_tool=True)
            models.build_model = lambda model_id: (fake2, fake2.model)
            turn2 = c.post("/chat", json={"sessionId": sid, "message": "再验证一次",
                                          "modelId": mid}).json()["data"]["turnId"]
            approval = None
            for _ in range(80):
                aps = c.get("/approvals").json()["data"]["items"]
                if aps:
                    approval = aps[0]
                    break
                time.sleep(0.15)
            check("permission.request raised", approval is not None and approval["tool"] == "Bash")
            if approval:
                check("approve decision", c.post(f"/approvals/{approval['id']}/decide",
                                                 json={"allow": True}).status_code == 200)
                frames2 = []
                for _ in range(80):
                    for line in c.get(f"/chat/{turn2}/subscribe").text.splitlines():
                        if line.startswith("data: "):
                            frames2.append(json.loads(line[6:]))
                    if any(f["type"] in ("turn.completed", "turn.failed", "turn.interrupted")
                           for f in frames2):
                        break
                    time.sleep(0.2)
                check("approved turn completed", any(f["type"] == "turn.completed" for f in frames2))

            # 5. 定时任务真实执行（复用同一套 TurnRunner / agentscope 链路）
            c.post(f"/tasks/{tid}/run")
            runs = []
            for _ in range(80):
                runs = c.get(f"/tasks/{tid}/runs").json()["data"]["items"]
                if runs and runs[0]["status"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
                    break
                time.sleep(0.2)
            check("scheduled task executed",
                  bool(runs) and runs[0]["status"] == "COMPLETED" and bool(runs[0]["turn_id"]),
                  str(runs[0] if runs else "no runs")[:220])
            c.put("/settings", json={"permissionMode": "bypass"})
        finally:
            models.build_model = original

    print("\nRESULT:", sum(ok), "/", len(ok), "passed")
    if not all(ok):
        sys.exit(1)


if __name__ == "__main__":
    main()
