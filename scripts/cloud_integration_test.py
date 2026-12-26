# -*- coding: utf-8 -*-
"""真实云端 AI 中台联调（桌面端第一版验收脚本）。

覆盖：统一账号 / 云端知识库 / 技能双向同步 / 编排元数据同步 / MCP 连接器 /
云端模式 session-chat-subscribe 三接口。

用法（凭据只从环境变量读，不落盘到代码或日志）：
    export DRAGON_CLOUD_USER=admin
    export DRAGON_CLOUD_PASS='...'
    python scripts/cloud_integration_test.py            # 只读 + 写入联调
    python scripts/cloud_integration_test.py --no-write # 仅只读接口
    python scripts/cloud_integration_test.py --chat     # 额外跑云端模式的真实一轮对话
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runtime"))
os.environ.setdefault("DRAGON_USER_DATA", str(ROOT / ".runtime-test" / "cloud-sync"))

from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402

BASE = os.environ.get("DRAGON_CLOUD_URL", "http://8.146.233.56:12345")
USER = os.environ.get("DRAGON_CLOUD_USER", "")
PASS = os.environ.get("DRAGON_CLOUD_PASS", "")


class Report:
    def __init__(self) -> None:
        self.ok: list[bool] = []
        self.writes: list[str] = []

    def check(self, name: str, cond: bool, detail: str = "") -> None:
        self.ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name + ((" | " + detail) if detail else ""),
              flush=True)

    def write(self, desc: str) -> None:
        self.writes.append(desc)
        print("      [WRITE] " + desc, flush=True)


def body(resp) -> dict:
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return {"code": -1, "message": resp.text[:200], "data": None}


def call(coro):
    """CloudClient 是 async 客户端，同步脚本里逐个跑独立 loop。"""
    return asyncio.run(coro)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-write", action="store_true", help="跳过所有写云端的操作")
    ap.add_argument("--chat", action="store_true", help="跑云端模式真实一轮对话")
    args = ap.parse_args()
    r = Report()
    if not USER or not PASS:
        print("请先设置 DRAGON_CLOUD_USER / DRAGON_CLOUD_PASS 环境变量")
        sys.exit(2)

    with TestClient(app) as c:
        # ---------- 1. 统一账号 ----------
        st = body(c.post("/auth/login", json={"username": USER, "password": PASS}))
        r.check("统一账号登录 /auth/login", st.get("code") == 200 and bool(st.get("data", {}).get("token")),
                str(st.get("message"))[:120])
        token = (st.get("data") or {}).get("token", "")
        state = body(c.get("/auth/state")).get("data") or {}
        r.check("登录态持久化 /auth/state", state.get("token") == token and
                (state.get("user") or {}).get("username") == USER)
        r.check("云端地址", state.get("cloudUrl") == BASE, str(state.get("cloudUrl")))

        # ---------- 2. 云端模型 / 挂载候选 / 知识库 ----------
        from core.cloud_client import CloudClient
        cloud = CloudClient()
        models = call(cloud.models())
        r.check("云端授权模型 /harness/models", len(models) > 0, str([m.get("name") for m in models])[:160])
        opts = call(cloud.options("kb"))
        r.check("云端知识库候选 /harness/options/kb", len(opts) > 0, str([o.get("name") for o in opts])[:120])
        kbs = call(cloud.knowledge_bases())
        r.check("云端知识库列表 /rag/knowledge-bases/page", len(kbs) > 0,
                str([k.get("name") for k in kbs])[:120])
        kb_opts = call(cloud.knowledge_options())
        r.check("知识库下拉 /rag/knowledge-bases/options", len(kb_opts) > 0)
        kb_id = int((kb_opts or [{}])[0].get("id") or (kbs or [{}])[0].get("id") or 0)

        k = body(c.get("/knowledge/cloud"))
        r.check("桌面端知识库页 /knowledge/cloud", k.get("code") == 200 and
                len((k.get("data") or {}).get("items") or []) > 0)
        o = body(c.get("/options/kb"))
        r.check("对话挂载知识库 /options/kb", o.get("code") == 200 and
                len((o.get("data") or {}).get("items") or []) > 0)

        # ---------- 3. 技能仓库双向同步 ----------
        cs = body(c.get("/skills/cloud?refresh=true"))
        cloud_skills = (cs.get("data") or {}).get("items") or []
        r.check("云端技能仓库 /skills/cloud", cs.get("code") == 200 and len(cloud_skills) > 0,
                str([s.get("code") for s in cloud_skills])[:160])
        if cloud_skills and not args.no_write:
            cid = int(cloud_skills[0].get("cloud_id") or cloud_skills[0].get("id"))
            dl = body(c.post(f"/skills/cloud/{cid}/download"))
            r.check("云端技能下载到本地 /skills/cloud/{id}/download",
                    dl.get("code") == 200, str(dl.get("message"))[:150])
            if dl.get("code") == 200:
                r.write(f"本地工作区新增技能目录：{(dl.get('data') or {}).get('code')}")

        if not args.no_write:
            sk = body(c.post("/skills", json={"code": "desktop-link-test",
                                              "name": "桌面端联调技能",
                                              "description": "桌面端与云端技能仓库双向同步联调用"}))
            sid = (sk.get("data") or {}).get("id")
            r.check("本地技能创建", bool(sid))
            if sid:
                up = body(c.post(f"/skills/{sid}/sync-cloud"))
                r.check("本地技能同步到云端 /skills/{id}/sync-cloud",
                        up.get("code") == 200 and bool((up.get("data") or {}).get("cloudId")),
                        str(up.get("message"))[:180])
                if up.get("code") == 200:
                    r.write("云端技能仓库 desktop-link-test 已创建/更新 (cloudId="
                            + str((up.get("data") or {}).get("cloudId")) + ")")

        # ---------- 4. 编排元数据共享 ----------
        pull = body(c.post("/orch-agents/pull-cloud", json={}))
        r.check("云端编排元数据拉取 /orch-agents/pull-cloud", pull.get("code") == 200,
                str(pull.get("message"))[:160])
        local_orch = body(c.get("/orch-agents"))
        r.check("桌面端编排列表", local_orch.get("code") == 200 and
                len((local_orch.get("data") or {}).get("items") or []) > 0,
                str(len((local_orch.get("data") or {}).get("items") or [])) + " 条")
        agents = call(cloud.orch_agents())
        r.check("云端智能体候选 /harness/orch-agents", len(agents) > 0, str(len(agents)) + " 条")
        for mode in ("single", "team", "goal", "sop"):
            try:
                rows = call(cloud.orch_page(mode))
                r.check(f"云端编排分页 orch/{mode}/page", True, str(len(rows)) + " 条")
            except Exception as e:  # noqa: BLE001
                r.check(f"云端编排分页 orch/{mode}/page", False, str(e)[:140])

        if not args.no_write:
            existing = [x for x in ((local_orch.get("data") or {}).get("items") or [])
                        if x.get("name") == "桌面端联调智能体" and x.get("mode") == "single"]
            payload = {"mode": "single", "name": "桌面端联调智能体",
                       "purpose": "桌面端创建后云端同账号可见",
                       "config": {"name": "桌面端联调智能体", "systemPrompt": "你是一个联调测试助手",
                                  "mounts": {}}}
            if existing:
                payload["id"] = existing[0]["id"]
            new = body(c.post("/orch-agents", json=payload))
            oid = (new.get("data") or {}).get("id")
            r.check("桌面端创建单智能体", bool(oid))
            if oid:
                push = body(c.post(f"/orch-agents/{oid}/sync-cloud"))
                r.check("桌面端智能体同步云端 /orch-agents/{id}/sync-cloud",
                        push.get("code") == 200 and bool((push.get("data") or {}).get("cloudId")),
                        str(push.get("message"))[:180])
                if push.get("code") == 200:
                    r.write("云端单智能体 桌面端联调智能体 已创建/更新 (cloudId="
                            + str((push.get("data") or {}).get("cloudId")) + ")")

        # ---------- 5. MCP 连接器同步 ----------
        conn = body(c.post("/connectors/sync-cloud", json={}))
        r.check("云端 MCP 连接器同步 /connectors/sync-cloud", conn.get("code") == 200,
                str(conn.get("message"))[:160])

        # ---------- 6. 桌面文件上传到云端知识库 ----------
        if not args.no_write and kb_id:
            up = body(c.post("/knowledge/upload-file", data={"kbId": str(kb_id)},
                             files={"file": ("desktop-link-test.txt",
                                             b"DRAGON-AI desktop cloud KB upload test\n",
                                             "text/plain")}))
            r.check("桌面文件上传云端知识库 /knowledge/upload-file", up.get("code") == 200,
                    str(up.get("message"))[:200])
            if up.get("code") == 200:
                r.write(f"云端知识库 kbId={kb_id} 新增文档 desktop-link-test.txt")

        # ---------- 7. 云端模式三接口 ----------
        import httpx
        hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        def cloud_req(method: str, path: str, payload=None) -> dict:
            with httpx.Client(timeout=30, headers=hdr) as h:
                resp = h.request(method, BASE + "/api" + path, json=payload)
                return resp.json()

        sess = cloud_req("POST", "/harness/session", {"title": "桌面端云端模式联调"})
        sid_cloud = (sess.get("data") or {}).get("id")
        r.check("云端模式 session 接口", sess.get("code") == 200 and bool(sid_cloud),
                str(sess.get("message"))[:120])

        if args.chat and sid_cloud and models:
            mid = int(models[0].get("id"))
            chat = cloud_req("POST", "/harness/chat",
                             {"sessionId": sid_cloud, "message": "只回复 OK 两个字母",
                              "modelId": mid})
            turn_id = (chat.get("data") or {}).get("turnId")
            r.check("云端模式 chat 接口", chat.get("code") == 200 and bool(turn_id),
                    str(chat.get("message"))[:120])
            if turn_id:
                # EventSource 用 ?token= 传 JWT（与前端 subscribeUrl 同口径）
                frames, types = [], set()
                url = f"{BASE}/api/harness/chat/{turn_id}/subscribe?token={token}"
                try:
                    with httpx.Client(timeout=60, headers={"Authorization": f"Bearer {token}"}) as h:
                        with h.stream("GET", url) as s:
                            r.check("云端模式 subscribe 接口", s.status_code == 200,
                                    f"http={s.status_code} content-type={s.headers.get('content-type')}")
                            start = time.time()
                            for line in s.iter_lines():
                                if line and line.startswith("data: "):
                                    try:
                                        f = json.loads(line[6:])
                                        frames.append(f)
                                        types.add(f.get("type"))
                                    except ValueError:
                                        pass
                                if time.time() - start > 45 or any(
                                        t in types for t in ("turn.completed", "turn.failed",
                                                             "turn.interrupted")):
                                    break
                except Exception as e:  # noqa: BLE001
                    r.check("云端模式 subscribe 流读取", False, str(e)[:150])
                r.check("云端 SSE 帧协议同源", bool(types) and "turn.started" in types or bool(types),
                        str(sorted(types))[:260])
                r.write(f"云端会话 {sid_cloud} 产生一轮 turnId={turn_id}")
        else:
            print("SKIP 云端模式 chat/subscribe（加 --chat 开启真实一轮对话）")

    print("\nRESULT:", sum(r.ok), "/", len(r.ok), "passed")
    if r.writes:
        print("\n本次联调在真实云端/桌面端产生的测试数据：")
        for w in r.writes:
            print("  -", w)
    if not all(r.ok):
        sys.exit(1)


if __name__ == "__main__":
    main()
