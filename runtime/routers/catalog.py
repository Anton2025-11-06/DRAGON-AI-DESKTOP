# -*- coding: utf-8 -*-
"""资源目录：模型 / 技能仓库 / 云端知识库 / 编排智能体 / 挂载选项 / MCP / 账号。"""
from __future__ import annotations

import ast
import asyncio
import io
import json
import logging
import re
import time
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Query, UploadFile

from core import config, db, mcp_auth, mcp_client, models, orch_sync, workspace as ws_mod
from core.cloud_client import (
    AUTH_EXPIRED_MESSAGE, AUTH_MISSING_MESSAGE, CloudClient, CloudError, jwt_exp,
)

router = APIRouter(tags=["资源目录"])
log = logging.getLogger("dragon.desktop.catalog")


def _ok(data=None, message: str = "success"):
    return {"code": 200, "data": data, "message": message}


def _err(code: int, message: str):
    return {"code": code, "data": None, "message": message}


# ==================== 账号与云端连接 ====================

@router.get("/auth/state")
async def auth_state():
    token = str(db.get_setting("cloudToken", "") or "")
    # 云端 JWT 只有 8 小时：过期了就别再拿着「已登录」去撞 403，当场清掉并标记 expired
    exp = jwt_exp(token) if token else None
    if token and exp is not None and exp <= time.time():
        db.set_setting("cloudToken", "")
        db.set_setting("cloudAuthExpired", True)
        token = ""
    return _ok({
        "cloudUrl": db.get_setting("cloudUrl", config.DEFAULT_CLOUD_URL),
        "token": token,
        "user": db.get_setting("cloudUser"),
        # 只有「曾有登录态、后来失效」才为 True；主动登出 / 从未登录均为 False
        "tokenExpired": bool(not token and db.get_setting("cloudAuthExpired", False)),
        "mode": db.get_setting("mode", "local"),
        "permissionMode": db.get_setting("permissionMode", config.PERMISSION_BYPASS),
        # 本地模型与云端模型各自一套自增 id：只存一格 activeModelId，切模式后就会
        # 把云端 id 拿去 local_models 里查，报「模型不存在或已停用」
        "activeModelId": db.get_setting("activeModelId"),
        "activeModelIdLocal": db.get_setting("activeModelIdLocal"),
        "activeModelIdCloud": db.get_setting("activeModelIdCloud"),
    })


@router.post("/auth/cloud-url")
async def set_cloud_url(body: dict):
    url = str(body.get("cloudUrl") or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        return _err(400, "云端地址必须是 http:// 或 https://")
    db.set_setting("cloudUrl", url)
    return _ok({"cloudUrl": url}, "已保存")


@router.post("/auth/login")
async def login_cloud(body: dict):
    try:
        cloud = CloudClient()
        data = await cloud.login(str(body.get("username") or ""),
                                 str(body.get("password") or ""))
        return _ok({"user": data.get("user"), "token": cloud.token})
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(500, str(e))


@router.post("/auth/logout")
async def logout_cloud():
    try:
        await CloudClient().logout()
    except Exception:  # noqa: BLE001
        db.set_setting("cloudToken", "")
        db.set_setting("cloudUser", None)
    return _ok(message="已登出")


@router.put("/settings")
async def update_settings(body: dict):
    allowed = {"mode", "permissionMode", "activeModelId",
               "activeModelIdLocal", "activeModelIdCloud", "cloudUrl",
               # 语音：auto/remote/local 档位、界面选定的 ASR 模型、默认本地模型档
               "voiceEngine", "asrModelId", "whisperModel", "voiceLang"}
    if "asrModelId" in body:
        mid = body.get("asrModelId")
        if mid and not db.query_one("SELECT id FROM local_models WHERE id=?", (int(mid),)):
            return _err(400, "选定的语音模型不存在，请先在「模型配置」里保存")
    for k, v in body.items():
        if k in allowed:
            db.set_setting(k, v)
    return _ok(message="已保存")


# ==================== 模型配置 ====================

@router.get("/models")
async def list_models():
    items = models.list_models()
    return _ok({"items": items, "total": len(items)})


@router.get("/models/usable")
async def usable_models():
    return _ok({"items": models.list_models(enabled_only=True)})


@router.post("/models")
async def save_model(body: dict):
    try:
        return _ok(models.save_model(body), "已保存")
    except ValueError as e:
        return _err(400, str(e))


@router.delete("/models/{model_id}")
async def delete_model(model_id: int):
    models.delete_model(model_id)
    return _ok(message="已删除")


@router.post("/models/{model_id}/test")
async def test_model(model_id: int):
    """连通性测试：直接问一句极短的问题，验证凭据与 base_url。"""
    try:
        mdl, name = models.build_model(model_id)
        # agentscope 2.x 的基类 Msg 要求 content 是 block 列表，
        # 传裸字符串会在本地 pydantic 校验就拦下（根本发不出请求）；
        # UserMsg 与 runner 同口径，接受纯文本并自动归一化。
        # 模型 __call__ 收 Msg 列表，返回的是 ChatResponse 流（async generator），
        # 必须消费到最后一帧才能拿到完整回复。
        from agentscope.message import UserMsg
        stream = await mdl([UserMsg(name="user", content="ping")])
        reply = None
        async for chunk in stream:
            reply = chunk
        # reply.content 是 block 列表（TextBlock 可能是 dict 或对象）：拼出纯文本
        content = getattr(reply, "content", "") or ""
        if isinstance(content, list):
            text = "".join(
                (b.get("text", "") if isinstance(b, dict) else getattr(b, "text", ""))
                for b in content)
        else:
            text = str(content)
        return _ok({"ok": True, "modelName": name, "reply": text[:200]})
    except Exception as e:  # noqa: BLE001
        raw = str(e)
        # 原始英文堆栈直接甩给用户等于没说：常见几类翻成人话
        low = raw.lower()
        if "api_key" in low or "authentication" in low or "unauthorized" in low or "401" in low:
            msg = "密钥无效或已过期，请检查 API 密钥"
        elif "connect" in low or "timeout" in low or "getaddrinfo" in low:
            msg = "无法连接接口地址，请检查网络与地址是否正确"
        elif "not found" in low or "404" in low:
            msg = "接口地址或模型名不存在（404）"
        else:
            msg = raw[:200]
        return _err(400, msg)


# ==================== 本地/云端技能仓库 ====================

@router.get("/skills")
async def local_skills():
    rows = db.query("SELECT * FROM local_skills ORDER BY id DESC")
    return _ok({"items": [{**r, "status": bool(r["status"])} for r in rows]})


@router.post("/skills")
async def create_skill(body: dict):
    """在本地技能仓库创建一个技能目录（含 SKILL.md frontmatter）。"""
    code = str(body.get("code") or "").strip()
    name = str(body.get("name") or "").strip()
    desc = str(body.get("description") or name).strip()
    content = str(body.get("content") or "").strip()
    if not code or not name:
        return _err(400, "code 与 name 必填")
    if not all(c.isalnum() or c in "-_" for c in code):
        return _err(400, "code 只能包含字母、数字、-、_")
    skill_dir = config.SKILLS_DIR / code
    skill_dir.mkdir(parents=True, exist_ok=True)
    if not content:
        content = f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n\n{desc}\n"
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
    ts = db.now()
    existing = db.query_one("SELECT id FROM local_skills WHERE code=?", (code,))
    if existing:
        db.execute("UPDATE local_skills SET name=?,description=?,path=?,updated_at=? WHERE id=?",
                   (name, desc, str(skill_dir), ts, existing["id"]))
        sid = existing["id"]
    else:
        sid = db.execute("INSERT INTO local_skills(name,code,description,category,path,status,"
                         "cloud_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (name, code, desc, str(body.get("category") or ""),
                          str(skill_dir), 1, body.get("cloudId"), ts, ts))
    return _ok(db.query_one("SELECT * FROM local_skills WHERE id=?", (sid,)), "已保存")


@router.delete("/skills/{skill_id}")
async def delete_skill(skill_id: int):
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if row:
        import shutil
        p = Path(row["path"])
        if p.exists() and config.SKILLS_DIR in p.parents:
            shutil.rmtree(p, ignore_errors=True)
        db.execute("DELETE FROM local_skills WHERE id=?", (skill_id,))
    return _ok(message="已删除")


@router.get("/skills/{skill_id}/content")
async def skill_content(skill_id: int):
    """读 SKILL.md 原文供编辑。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "技能不存在")
    p = Path(row["path"]) / "SKILL.md"
    if not p.exists():
        return _err(400, "技能目录缺少 SKILL.md")
    return _ok({"id": skill_id, "name": row["name"], "code": row["code"],
                "description": row["description"],
                "content": p.read_text(encoding="utf-8", errors="replace")})


@router.put("/skills/{skill_id}")
async def update_skill(skill_id: int, body: dict):
    """编辑保存：写回 SKILL.md 并同步 frontmatter 的 name/description。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "技能不存在")
    content = str(body.get("content") or "")
    if not content.strip():
        return _err(400, "技能内容不能为空")
    name = str(body.get("name") or row["name"]).strip()
    desc = str(body.get("description") or row["description"] or name).strip()
    # frontmatter 存在则替换其中的 name/description，不存在则补一个
    if content.lstrip().startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            import re as _re
            fm = _re.sub(r"(?m)^name:.*$", f"name: {name}", fm)
            fm = _re.sub(r"(?m)^description:.*$", f"description: {desc}", fm)
            if "name:" not in fm:
                fm += f"\nname: {name}"
            if "description:" not in fm:
                fm += f"\ndescription: {desc}"
            content = "---" + fm + "---" + parts[2]
    else:
        content = f"---\nname: {name}\ndescription: {desc}\n---\n\n" + content
    p = Path(row["path"]) / "SKILL.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    db.execute("UPDATE local_skills SET name=?,description=?,updated_at=? WHERE id=?",
               (name, desc, db.now(), skill_id))
    return _ok(db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,)), "技能已保存")


# ==================== 技能目录多文件浏览 / 编辑 ====================
# 技能目录不止 SKILL.md：云端下发的技能常带 scripts/、references/、assets/ 等子目录
# 和其他文件（如 smart-charts 带 15 个 py 脚本），编辑必须覆盖整棵目录树。

_SKILL_IGNORE_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "venv", ".idea"}
_SKILL_FILE_MAX_BYTES = 512 * 1024


def _skill_root(row: dict) -> Optional[Path]:
    """校验技能目录仍是本地技能仓库下的真实目录（防 DB 里被改成任意路径）。"""
    raw = str(row.get("path") or "").strip()
    if not raw:
        return None
    try:
        root = Path(raw).resolve()
        repo = config.SKILLS_DIR.resolve()
    except OSError:
        return None
    if repo not in root.parents or not root.is_dir():
        return None
    return root


def _safe_rel(root: Path, rel: str) -> Optional[Path]:
    """rel → 技能目录下的绝对路径；越界（.. / 绝对路径 / 盘符）一律拒绝。"""
    norm = str(rel or "").strip().replace("\\", "/").strip("/")
    if not norm or ":" in norm:
        return None
    if any(part in ("..", "") for part in norm.split("/")):
        return None
    target = (root / norm).resolve()
    if target != root and root not in target.parents:
        return None
    return target


@router.get("/skills/{skill_id}/files")
async def skill_files(skill_id: int):
    """列出技能目录下的全部文件与子目录（扁平清单，前端自行组树）。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "技能不存在")
    root = _skill_root(row)
    if not root:
        return _err(400, "技能目录不存在或已被移动")
    items, dirs = [], []
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root).as_posix()
        if any(p in _SKILL_IGNORE_DIRS for p in rel.split("/")):
            continue
        if f.is_dir():
            dirs.append({"rel": rel})
        elif f.is_file():
            st = f.stat()
            items.append({"rel": rel, "name": f.name, "size": st.st_size,
                          "mtime": int(st.st_mtime)})
    return _ok({"id": skill_id, "code": row["code"], "name": row["name"],
                "items": items, "dirs": dirs})


@router.get("/skills/{skill_id}/file")
async def skill_read_file(skill_id: int, rel: str = Query("SKILL.md")):
    """读技能目录下单个文件：文本回内容；二进制/超大文件只回元信息。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "技能不存在")
    root = _skill_root(row)
    if not root:
        return _err(400, "技能目录不存在或已被移动")
    target = _safe_rel(root, rel)
    if not target or not target.exists():
        return _err(404, "文件不存在")
    if target.is_dir():
        return _err(400, "目标是一个目录")
    size = target.stat().st_size
    rel_norm = target.relative_to(root).as_posix()
    with target.open("rb") as fh:
        head = fh.read(8192)
        if b"\x00" in head:
            return _ok({"rel": rel_norm, "binary": True, "size": size,
                        "truncated": False, "content": ""})
        data = head + fh.read(_SKILL_FILE_MAX_BYTES + 1 - len(head))
    truncated = len(data) > _SKILL_FILE_MAX_BYTES
    if truncated:
        data = data[:_SKILL_FILE_MAX_BYTES]
    return _ok({"rel": rel_norm, "binary": False, "size": size,
                "truncated": truncated,
                "content": data.decode("utf-8", errors="replace")})


@router.put("/skills/{skill_id}/file")
async def skill_write_file(skill_id: int, body: dict):
    """保存技能目录下单个文件；SKILL.md 额外把 frontmatter 同步回技能登记表。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "技能不存在")
    root = _skill_root(row)
    if not root:
        return _err(400, "技能目录不存在或已被移动")
    content = str(body.get("content") if body.get("content") is not None else "")
    if len(content.encode("utf-8")) > _SKILL_FILE_MAX_BYTES:
        return _err(400, f"文件超过 {_SKILL_FILE_MAX_BYTES // 1024}KB，暂不支持在线保存")
    target = _safe_rel(root, str(body.get("rel") or ""))
    if not target:
        return _err(400, "非法文件路径")
    if target.exists() and target.is_dir():
        return _err(400, "目标是一个目录，不能按文件写入")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    rel_norm = target.relative_to(root).as_posix()
    name, desc = row["name"], row["description"]
    if rel_norm == "SKILL.md":
        # 直接改 SKILL.md 里的 frontmatter 就是改技能元数据：name/description 跟随落库
        fm_name, fm_desc = _parse_frontmatter(content)
        name = fm_name or name
        desc = fm_desc or desc or name
    db.execute("UPDATE local_skills SET name=?,description=?,updated_at=? WHERE id=?",
               (name, desc, db.now(), skill_id))
    return _ok({"rel": rel_norm}, "已保存")


@router.post("/skills/{skill_id}/file")
async def skill_create_file(skill_id: int, body: dict):
    """新建空文件或子目录（dir=true）。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "技能不存在")
    root = _skill_root(row)
    if not root:
        return _err(400, "技能目录不存在或已被移动")
    target = _safe_rel(root, str(body.get("rel") or ""))
    if not target or target == root:
        return _err(400, "非法路径")
    if target.exists():
        return _err(400, "同名文件或目录已存在")
    if body.get("dir"):
        target.mkdir(parents=True, exist_ok=True)
    else:
        if target.parent.exists() and not target.parent.is_dir():
            return _err(400, "父路径不是目录")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(body.get("content") or ""), encoding="utf-8")
    db.execute("UPDATE local_skills SET updated_at=? WHERE id=?", (db.now(), skill_id))
    return _ok({"rel": target.relative_to(root).as_posix()}, "已创建")


@router.delete("/skills/{skill_id}/file")
async def skill_delete_file(skill_id: int, rel: str = Query(...)):
    """删除技能目录下的单个文件/子目录（SKILL.md 不允许删，整个技能请用删除技能）。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "技能不存在")
    root = _skill_root(row)
    if not root:
        return _err(400, "技能目录不存在或已被移动")
    target = _safe_rel(root, rel)
    if not target or target == root:
        return _err(400, "非法文件路径")
    if target.relative_to(root).as_posix() == "SKILL.md":
        return _err(400, "SKILL.md 是技能入口文件，不能删除")
    if not target.exists():
        return _err(404, "文件不存在")
    if target.is_dir():
        import shutil
        shutil.rmtree(target, ignore_errors=True)
    else:
        target.unlink(missing_ok=True)
        # 删掉目录里最后一个文件后，顺手回收变空的父目录（根目录本身不删）
        parent = target.parent
        while parent != root and root in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    db.execute("UPDATE local_skills SET updated_at=? WHERE id=?", (db.now(), skill_id))
    return _ok(message="已删除")


def _install_skill_zip(zbytes: bytes, fallback_code: str, cloud_id=None) -> dict:
    """解压技能 zip 到 workspace/skills/ 并登记（云端下载与本地上传共用）。"""
    zf = zipfile.ZipFile(io.BytesIO(zbytes))
    names = zf.namelist()
    md_entry = next((n for n in names if n.replace("\\", "/").split("/")[-1] == "SKILL.md"), None)
    if not md_entry:
        raise ValueError("技能包里没有 SKILL.md")
    parts = md_entry.replace("\\", "/").split("/")
    prefix = "/".join(parts[:-1]) if len(parts) > 1 else ""
    code = prefix or fallback_code
    if not all(c.isalnum() or c in "-_" for c in code):
        code = fallback_code
    target = config.SKILLS_DIR / code
    target.mkdir(parents=True, exist_ok=True)
    for n in names:
        norm = n.replace("\\", "/")
        if norm.startswith("/") or ".." in norm.split("/"):
            continue
        rel = norm[len(prefix) + 1:] if prefix and (norm == prefix or norm.startswith(prefix + "/")) else norm
        if not rel or rel == ".":
            continue
        dest = (target / rel).resolve()
        if target.resolve() not in dest.parents:
            continue
        if norm.endswith("/"):
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(n))
    md = (target / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    name, desc = _parse_frontmatter(md)
    name = name or code
    desc = desc or name
    ts = db.now()
    existing = db.query_one("SELECT id FROM local_skills WHERE code=?", (code,))
    if existing:
        db.execute("UPDATE local_skills SET name=?,description=?,path=?,cloud_id=?,updated_at=?"
                   " WHERE id=?", (name, desc, str(target), cloud_id, ts, existing["id"]))
        sid = existing["id"]
    else:
        sid = db.execute("INSERT INTO local_skills(name,code,description,category,path,"
                         "status,cloud_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (name, code, desc, "", str(target), 1, cloud_id, ts, ts))
    return db.query_one("SELECT * FROM local_skills WHERE id=?", (sid,))


@router.post("/skills/upload-zip")
async def upload_skill_zip(file: UploadFile = File(...)):
    """本地上传技能 zip 包安装到技能仓库。"""
    try:
        zbytes = await file.read()
        row = _install_skill_zip(zbytes, f"upload-{db.new_id()[:8]}")
        return _ok(row, "技能包已安装到本地仓库")
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/skills/optimize")
async def optimize_skill(body: dict):
    """AI 优化技能内容：用默认模型重写 SKILL.md，返回优化稿供用户预览后保存。"""
    content = str(body.get("content") or "").strip()
    if not content:
        return _err(400, "请先填写技能内容")
    try:
        mid = models.default_model_id()
        if not mid:
            return _err(400, "还没有可用模型：请先在模型配置添加并选用")
        mdl, name = models.build_model(int(mid))
        from agentscope.message import UserMsg
        prompt = (
            "你是 Agent Skill 编写专家。请优化下面这份 SKILL.md："
            "保留 frontmatter 的 name/description 语义（可润色 description 使其更准确），"
            "正文改为清晰可执行的步骤指引：明确触发场景、输入输出、步骤顺序、"
            "Windows 环境注意事项（命令用 cmd/Python 兼容写法）、常见错误与兜底。"
            "只输出优化后的完整 SKILL.md 内容，不要解释。\n\n" + content)
        stream = await mdl([UserMsg(name="user", content=prompt)])
        reply = None
        async for chunk in stream:
            reply = chunk
        c = getattr(reply, "content", "") or ""
        if isinstance(c, list):
            text = "".join((b.get("text", "") if isinstance(b, dict) else getattr(b, "text", ""))
                           for b in c)
        else:
            text = str(c)
        text = text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1]
            if text.endswith("```"):
                text = text[:-3]
        return _ok({"content": text.strip(), "modelName": name})
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/skills/{skill_id}/sync-cloud")
async def push_skill(skill_id: int):
    """本地技能打包成 SKILL.zip 上传到云端技能仓库。"""
    row = db.query_one("SELECT * FROM local_skills WHERE id=?", (skill_id,))
    if not row:
        return _err(404, "本地技能不存在")
    skill_dir = Path(row["path"])
    if not skill_dir.is_dir() or not (skill_dir / "SKILL.md").exists():
        return _err(400, "技能目录缺少 SKILL.md")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(skill_dir.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=str(f.relative_to(skill_dir.parent)))
    try:
        cloud = CloudClient()
        zbytes = buf.getvalue()
        desc = row["description"] or row["name"]
        cloud_id = row["cloud_id"]
        if cloud_id:
            # 已同步过：替换云端技能目录，避免重复 create 报「技能标识已存在」
            await cloud.skill_replace(int(cloud_id), row["name"], desc, zbytes,
                                      row["category"] or "")
            action = "已更新云端技能仓库"
        else:
            try:
                data = await cloud.skill_upload(row["name"], row["code"], desc, zbytes,
                                                row["category"] or "")
            except CloudError as e:
                # 云端已存在同 code（例如其他端创建）：找到它并走替换口
                if "已存在" not in str(e):
                    raise
                pages = await cloud.skills_page()
                hit = next((p for p in pages if p.get("code") == row["code"]), None)
                if not hit:
                    raise
                cloud_id = int(hit["id"])
                await cloud.skill_replace(cloud_id, row["name"], desc, zbytes,
                                          row["category"] or "")
            else:
                cloud_id = (data or {}).get("id") if isinstance(data, dict) else None
            action = "已同步到云端技能仓库"
        db.execute("UPDATE local_skills SET cloud_id=?, updated_at=? WHERE id=?",
                   (cloud_id, db.now(), skill_id))
        return _ok({"cloudId": cloud_id}, action)
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


def _cloud_skill_items(rows: list[dict]) -> list[dict]:
    return [{**r, "raw": db.jload(r["raw_json"], {})} for r in rows]


@router.get("/skills/cloud")
async def cloud_skills(refresh: bool = False):
    """列云端技能仓库（先读缓存；refresh=true 或缓存空时拉云端并全量对齐缓存）。"""
    cached = db.query("SELECT * FROM cloud_skills ORDER BY cloud_id DESC")
    if not refresh and cached:
        last = max((r.get("synced_at") or "" for r in cached), default="")
        return _ok({"items": _cloud_skill_items(cached), "syncedAt": last})
    try:
        rows = await CloudClient().skills_page()
    except Exception as e:  # noqa: BLE001
        # 主动刷新失败必须如实报错：以前静默回退旧缓存还回 200，界面既没报错也没变化，
        # 「刷新云端」看起来就是个假按钮
        return _err(400, str(e))
    seen: list[int] = []
    ts = db.now()
    for r in rows:
        cid = r.get("id")
        if cid is None:
            continue
        cid = int(cid)
        seen.append(cid)
        db.execute("INSERT INTO cloud_skills(cloud_id,name,code,description,category,raw_json,"
                   "synced_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(cloud_id) DO UPDATE SET "
                   "name=excluded.name, code=excluded.code, description=excluded.description,"
                   "category=excluded.category, raw_json=excluded.raw_json,"
                   "synced_at=excluded.synced_at",
                   (cid, r.get("name") or r.get("code") or str(cid), r.get("code") or "",
                    r.get("description") or "", r.get("category") or "", db.jdump(r), ts))
    # 全量对齐：云端已删除（或换了账号）的技能不能一直赖在缓存里
    if seen:
        marks = ",".join("?" for _ in seen)
        db.execute(f"DELETE FROM cloud_skills WHERE cloud_id IS NULL OR cloud_id NOT IN ({marks})",
                   tuple(seen))
    else:
        db.execute("DELETE FROM cloud_skills")
    items = _cloud_skill_items(db.query("SELECT * FROM cloud_skills ORDER BY cloud_id DESC"))
    return _ok({"items": items, "syncedAt": ts, "refreshed": True})


@router.post("/skills/cloud/{cloud_id}/download")
async def pull_skill(cloud_id: int):
    """从云端技能仓库下载 SKILL.zip 解压到本地 workspace/skills/。"""
    try:
        zbytes = await CloudClient().skill_download(cloud_id)
        zf = zipfile.ZipFile(io.BytesIO(zbytes))
        names = zf.namelist()
        md_entry = next((n for n in names if n.replace("\\", "/").split("/")[-1] == "SKILL.md"), None)
        if not md_entry:
            return _err(400, "技能包里没有 SKILL.md")
        parts = md_entry.replace("\\", "/").split("/")
        # 云端 zip 有两种形态：<code>/SKILL.md 与根目录 SKILL.md（平铺资源）
        prefix = "/".join(parts[:-1]) if len(parts) > 1 else ""
        cached = db.query_one("SELECT code,description FROM cloud_skills WHERE cloud_id=?",
                             (cloud_id,))
        code = prefix or (cached or {}).get("code") or f"cloud-skill-{cloud_id}"
        target = config.SKILLS_DIR / code
        target.mkdir(parents=True, exist_ok=True)
        for n in names:
            norm = n.replace("\\", "/")
            if norm.startswith("/") or ".." in norm.split("/"):
                continue
            rel = norm[len(prefix) + 1:] if prefix and (norm == prefix or norm.startswith(prefix + "/")) else norm
            if not rel or rel == ".":
                continue
            dest = (target / rel).resolve()
            if target.resolve() not in dest.parents:
                continue
            if norm.endswith("/"):
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(n))
        md = (target / "SKILL.md").read_text(encoding="utf-8", errors="replace")
        name, desc = _parse_frontmatter(md)
        name = name or code
        desc = desc or (cached or {}).get("description") or name
        ts = db.now()
        existing = db.query_one("SELECT id FROM local_skills WHERE code=?", (code,))
        if existing:
            db.execute("UPDATE local_skills SET name=?,description=?,path=?,cloud_id=?,updated_at=?"
                       " WHERE id=?", (name, desc, str(target), cloud_id, ts,
                                       existing["id"]))
            sid = existing["id"]
        else:
            sid = db.execute("INSERT INTO local_skills(name,code,description,category,path,"
                             "status,cloud_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                             (name, code, desc, "", str(target), 1, cloud_id, ts, ts))
        return _ok(db.query_one("SELECT * FROM local_skills WHERE id=?", (sid,)), "已下载到本地技能仓库")
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


def _parse_frontmatter(md: str) -> tuple[str, str]:
    import re
    name, desc = "", ""
    m = re.match(r"^---\s*\n(.*?)\n---", md, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip() == "name":
                    name = v.strip().strip('"').strip("'")
                elif k.strip() == "description":
                    desc = v.strip().strip('"').strip("'")
    return name, desc


# ==================== 云端知识库 ====================

@router.get("/knowledge/cloud")
async def cloud_knowledge_bases(refresh: bool = True):
    try:
        rows = await CloudClient().knowledge_bases()
        return _ok({"items": rows})
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.get("/knowledge/docs")
async def cloud_knowledge_docs(kbId: int = 0, current: int = 1, size: int = 20,
                               name: str = ""):
    """库内文档列表（只读）：云端 JWT 留在 sidecar，渲染层拿不到 token 也能显示。

    云端那句「无权限 / 知识库不存在」原样顶到界面上，比在这里翻成「加载失败」有用；
    删除、改标题、构建向量这些写操作留在云端页面做，桌面端不重复一套。
    """
    if kbId <= 0:
        return _err(400, "请先选择一个知识库")
    try:
        return _ok(await CloudClient().docs_page(kbId, current, size, name))
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(500, f"读取文档列表失败：{e}")


# ==================== 云端文档预览（复用产物预览 ArtifactPreview） ====================
# 云端文档原件在 OSS，预览器只能读本地工作区，所以先把原件（或解析后正文）落成
# workspace/cloud-kb/kb-{id}/{docId}-{文件名} 缓存，再交给前端的产物预览组件渲染。

# 与前端 artifactFormat 对齐：这些后缀 ArtifactPreview 能直接内嵌渲染；
# 其余（老式 .doc/.wps/.ppt 等）auto 模式直接退到解析后正文，不让用户先看到「不支持」占位。
_KB_PREVIEW_EXT = {
    "png", "jpg", "jpeg", "gif", "svg", "webp", "bmp", "ico", "avif",
    "mp4", "webm", "mov", "ogv", "mkv", "avi", "wmv", "3gp", "3g2", "flv", "f4v",
    "mts", "m2ts", "mxf", "prores", "nev", "mpg", "mpeg", "m4v", "vob", "asf", "rm", "rmvb",
    "mp3", "wav", "aac", "ogg", "flac", "m4a", "wma", "opus",
    "pdf", "docx", "pptx",
    "xlsx", "xls", "xlt", "xltx", "xlsm", "xltm", "et", "ett", "csv", "tsv",
    "md", "markdown", "mdx", "txt", "html", "htm",
    "drawio", "dio", "excalidraw",
    "js", "mjs", "cjs", "ts", "cts", "mts", "jsx", "tsx", "vue", "svelte", "astro",
    "wxml", "wxss", "xhtml", "css", "scss", "sass", "less", "styl",
    "py", "pyw", "pyi", "java", "go", "php", "rb", "rs", "cs", "kt", "kts", "c", "cc",
    "cpp", "cxx", "h", "hh", "hpp", "hxx", "m", "swift", "dart", "lua", "r", "scala",
    "groovy", "gradle", "pl", "pm", "perl", "ex", "exs", "erl", "hrl", "hs", "clj", "cljs",
    "cljc", "fs", "fsx", "vb", "jl", "zig", "sol", "coffee", "elm",
    "json", "jsonl", "jsonc", "json5", "yaml", "yml", "xml", "toml", "ini", "cfg", "conf",
    "properties", "env", "graphql", "gql", "proto", "prisma", "tf", "tfvars", "hcl",
    "sh", "bash", "zsh", "fish", "command", "bat", "cmd", "ps1", "dockerfile", "makefile",
    "mk", "cmake", "bazel", "bzl", "nix", "nginx", "diff", "patch", "tex", "rst", "sql", "log",
    "gitignore", "gitattributes", "gitmodules", "dockerignore", "npmignore", "editorconfig",
}
_BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _kb_cache_dir(kb_id: int) -> Path:
    d = config.KB_CACHE_DIR / (f"kb-{int(kb_id)}" if kb_id > 0 else "misc")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_cache_name(name: str, fallback: str) -> str:
    """文件名清洗：Windows 非法字符换下划线、截断保留后缀，防目录穿越/路径过长。"""
    base = _BAD_FILENAME.sub("_", str(name or "").strip()).strip(" .")
    if len(base) > 120:
        stem, dot, ext = base.rpartition(".")
        base = (stem[:118 - len(ext)] + "." + ext) if dot and 0 < len(ext) <= 12 else base[:120]
    return base.strip(" .") or fallback


@router.get("/knowledge/doc/preview")
async def cloud_knowledge_doc_preview(docId: int = 0, kbId: int = 0,
                                      mode: str = "auto", refresh: bool = False):
    """把云端知识库文档落成本地缓存文件，交给产物预览（ArtifactPreview）渲染。

    mode: auto（默认，优先原件，原件不可用/格式不支持内嵌时退解析后正文）/
          original（强制原件）/ content（强制解析后正文，拼接切片存 .md）。
    回执 {docId, path, name, source: original|content, size, mediaType}。
    """
    if docId <= 0:
        return _err(400, "缺少文档 id")
    if mode not in ("auto", "original", "content"):
        mode = "auto"
    cache_dir = _kb_cache_dir(kbId)
    cloud = CloudClient()
    errors: list[str] = []

    if mode in ("auto", "original"):
        try:
            meta = await cloud.doc_original(docId)
            url = str(meta.get("url") or "")
            if not url:
                raise CloudError("云端没有返回原件地址")
            doc_name = str(meta.get("docName") or "").strip() or f"文档-{docId}"
            file_name = str(meta.get("fileName") or "").strip()
            file_ext = str(meta.get("fileExt") or "").strip().lstrip(".").lower()
            if not file_ext and "." in file_name:
                file_ext = file_name.rsplit(".", 1)[-1].lower()
            if not file_name:
                file_name = f"{doc_name}.{file_ext}" if file_ext else doc_name
            if mode == "auto" and file_ext not in _KB_PREVIEW_EXT:
                raise CloudError(f"原件格式 .{file_ext or '未知'} 不支持内嵌预览")
            dest = cache_dir / f"{docId}-{_safe_cache_name(file_name, f'doc-{docId}')}"
            want = int(meta.get("fileSize") or 0)
            if not refresh and dest.is_file() and (want <= 0 or dest.stat().st_size == want):
                size = dest.stat().st_size
            else:
                size = await cloud.download_to(url, dest)
            return _ok({"docId": docId, "path": str(dest), "name": file_name,
                        "source": "original", "size": size,
                        "mediaType": str(meta.get("mediaType") or "")})
        except CloudError as e:
            errors.append(str(e))
            if mode == "original":
                return _err(400, str(e))
        except Exception as e:  # noqa: BLE001
            errors.append(str(e))
            if mode == "original":
                return _err(400, f"读取原件失败：{e}")

    # 解析后正文：云端把所有切片按序拼成一条 markdown 风味文本
    try:
        doc = await cloud.doc_content(docId)
        content = str(doc.get("content") or "")
        if not content.strip():
            raise CloudError("文档还没有可预览的解析正文（可能仍在解析中或内容为空）")
        title = str(doc.get("docName") or f"文档-{docId}").strip() or f"文档-{docId}"
        file_name = f"{title}.md"
        dest = cache_dir / f"{docId}-{_safe_cache_name(file_name, f'doc-{docId}.md')}"
        dest.write_text(content, encoding="utf-8")
        return _ok({"docId": docId, "path": str(dest), "name": file_name,
                    "source": "content", "size": dest.stat().st_size,
                    "mediaType": "text"})
    except CloudError as e:
        return _err(400, "；".join(errors + [str(e)]) if errors else str(e))
    except Exception as e:  # noqa: BLE001
        return _err(500, f"读取解析正文失败：{e}")


# ==================== 编排智能体（桌面与云端共享元数据） ====================

@router.get("/orch-agents")
async def list_orch_agents(mode: Optional[str] = None):
    sql = "SELECT * FROM orch_configs WHERE status=1"
    params: tuple = ()
    if mode:
        sql += " AND mode=?"
        params = (mode,)
    rows = db.query(sql + " ORDER BY updated_at DESC", params)
    # 自愈：旧版本把云端 page 摘要行（team 无 members / single 无 systemPrompt）
    # 直接落了库，打开列表时按 cloud_id 补 detail 并回写，避免选中执行时报
    # 「团队模式至少需要一个成员」
    stale = [r for r in rows if r.get("cloud_id")
             and orch_sync.is_summary_only(r["mode"], db.jload(r["config_json"], {}))]
    if stale:
        details = await asyncio.gather(
            *[orch_sync.fetch_detail(r["mode"], int(r["cloud_id"])) for r in stale])
        fixed = 0
        for r, detail in zip(stale, details):
            if detail:
                orch_sync.save_detail(r, r["mode"], detail)
                fixed += 1
        if fixed:
            rows = db.query(sql + " ORDER BY updated_at DESC", params)
    return _ok({"items": [{**r, "config": db.jload(r["config_json"], {}),
                           "status": bool(r["status"])} for r in rows]})


@router.post("/orch-agents")
async def save_orch_agent(body: dict):
    mode = str(body.get("mode") or "single")
    if mode not in ("single", "team", "goal", "sop"):
        return _err(400, "未知编排模式")
    cfg = body.get("config") or {}
    name = str(body.get("name") or cfg.get("name") or "").strip()
    if not name:
        return _err(400, "名称不能为空")
    ts = db.now()
    oid = body.get("id")
    if oid:
        db.execute("UPDATE orch_configs SET mode=?,name=?,purpose=?,config_json=?,status=?,"
                   "updated_at=? WHERE id=?",
                   (mode, name, str(body.get("purpose") or cfg.get("purpose") or ""),
                    db.jdump(cfg), 1 if body.get("status", True) else 0, ts, oid))
        row_id = int(oid)
    else:
        row_id = db.execute("INSERT INTO orch_configs(mode,cloud_id,name,purpose,config_json,"
                            "status,sync_state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                            (mode, body.get("cloudId"), name,
                             str(body.get("purpose") or cfg.get("purpose") or ""),
                             db.jdump(cfg), 1 if body.get("status", True) else 0,
                             "local", ts, ts))
    row = db.query_one("SELECT * FROM orch_configs WHERE id=?", (row_id,))
    return _ok({**row, "config": db.jload(row["config_json"], {}),
                "status": bool(row["status"])}, "已保存")


@router.delete("/orch-agents/{agent_id}")
async def delete_orch_agent(agent_id: int):
    db.execute("DELETE FROM orch_configs WHERE id=?", (agent_id,))
    return _ok(message="已删除")


@router.post("/orch-agents/{agent_id}/sync-cloud")
async def push_orch_agent(agent_id: int):
    """把桌面端创建的编排元数据推送到云端（同账号即时可见）。"""
    row = db.query_one("SELECT * FROM orch_configs WHERE id=?", (agent_id,))
    if not row:
        return _err(404, "编排配置不存在")
    body = db.jload(row["config_json"], {})
    body.setdefault("name", row["name"])
    body.setdefault("purpose", row["purpose"])
    body.setdefault("status", True)
    try:
        cloud = CloudClient()
        cloud_id = row["cloud_id"]
        if cloud_id:
            await cloud.orch_update(row["mode"], int(cloud_id), body)
            action = "已更新云端编排"
        else:
            result = await cloud.orch_create(row["mode"], body)
            cloud_id = (result or {}).get("id") if isinstance(result, dict) else None
            action = "已同步到云端"
        db.execute("UPDATE orch_configs SET cloud_id=?, sync_state='synced', updated_at=? "
                   "WHERE id=?", (cloud_id, db.now(), agent_id))
        return _ok({"cloudId": cloud_id, "syncState": "synced"}, action)
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/orch-agents/pull-cloud")
async def pull_orch_agents(body: dict = None):
    """从云端拉取同账号的编排元数据，在桌面端实例化执行。

    云端 page 列表行是精简摘要：单智能体不带 systemPrompt，团队/目标/SOP 不带
    config_json 正文（只给 leaderName/memberCount 之类概览）。若直接把 page 行当配置
    存下来，桌面端打开同步过来的智能体就是一片空白——必须逐条再取 detail 补全。
    """
    modes = (body or {}).get("modes") or ["single", "team", "goal", "sop"]
    cloud = CloudClient()
    pulled = 0
    skipped = 0
    errors: list[tuple[str, str]] = []

    normalize = orch_sync.normalize_detail

    for mode in modes:
        # 每个 mode 独立容错：一个模式列表拉失败不拖垮其它模式
        try:
            rows = await cloud.orch_page(mode)
        except Exception as e:  # noqa: BLE001
            log.warning("orch pull %s page failed: %s", mode, e)
            errors.append((mode, str(e)))
            # 未登录/登录过期是四个模式共同的前置条件，后续模式不用再撞一遍 403
            if str(e) in (AUTH_MISSING_MESSAGE, AUTH_EXPIRED_MESSAGE):
                break
            continue
        # 列表行只有摘要，取 detail 补全系统提示词 / 成员快照等完整配置；
        # 摘要行直接落库会覆盖已有的完整配置（打开就是一片空白），宁可不写
        items = [r for r in rows if r.get("id")]
        details: list = [None] * len(items)
        if items:
            sem = asyncio.Semaphore(6)

            async def _fetch_detail(cid_key):
                async with sem:
                    try:
                        return await cloud.orch_detail(mode, int(cid_key))
                    except Exception as e:  # noqa: BLE001
                        log.warning("orch pull %s#%s detail failed: %s", mode, cid_key, e)
                        return None

            # 并发拉详情：逐条串行在云端条数多时总耗时轻松超过前端请求超时
            details = list(await asyncio.gather(
                *(_fetch_detail(r.get("id")) for r in items)))
        for r, detail in zip(items, details):
            cid = r.get("id")
            name = r.get("name") or f"云端{mode}#{cid}"
            existing = db.query_one(
                "SELECT id, config_json FROM orch_configs WHERE cloud_id=? AND mode=? "
                "ORDER BY id LIMIT 1", (cid, mode))
            ts = db.now()
            if not detail:
                skipped += 1
                # 已存在就只刷新名字，config_json 保持上一次拉到的完整配置
                if existing:
                    db.execute("UPDATE orch_configs SET name=?,updated_at=? WHERE id=?",
                               (name, ts, existing["id"]))
                continue
            config_json = normalize(mode, detail)
            # 云端停用的配置落到 status 列：列表接口按 status=1 过滤，只写进
            # config_json 会让已停用配置在桌面端仍可用，重拉也恢复不了状态
            status = int(bool(config_json.get("status", True)))
            name = detail.get("name") or name
            purpose = (config_json.get("purpose") if isinstance(config_json, dict)
                       else None) or r.get("purpose") or ""
            if existing:
                db.execute("UPDATE orch_configs SET name=?,purpose=?,config_json=?,status=?,"
                           "sync_state='cloud',updated_at=? WHERE id=?",
                           (name, purpose, db.jdump(config_json), status, ts,
                            existing["id"]))
            else:
                db.execute("INSERT INTO orch_configs(mode,cloud_id,name,purpose,config_json,"
                           "status,sync_state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                           (mode, cid, name, purpose,
                            db.jdump(config_json), status, "cloud", ts, ts))
            pulled += 1
    if pulled == 0 and skipped == 0 and errors:
        # 多模式同因失败（如未登录）时按文案去重：同一句话只提示一次，不再逐模式重复；
        # 只有多类错误或部分模式失败时才带模式前缀定位
        grouped: dict[str, list[str]] = {}
        for mode, err in errors:
            grouped.setdefault(err, []).append(mode)
        if len(grouped) == 1:
            err, ms = next(iter(grouped.items()))
            if len(ms) == len(modes) or err in (AUTH_MISSING_MESSAGE, AUTH_EXPIRED_MESSAGE):
                return _err(400, err)
        return _err(400, "；".join(
            f"{'/'.join(ms)}: {err}" for err, ms in grouped.items()))
    msg = f"已从云端拉取 {pulled} 条编排配置"
    if skipped:
        msg += f"，{skipped} 条详情获取失败已跳过（保留原有配置）"
    return _ok({"pulled": pulled, "skipped": skipped}, msg)


# ==================== 挂载候选（与云端 /options/{kind} 同口径） ====================

@router.get("/options/{kind}")
async def options(kind: str):
    cloud = CloudClient()
    try:
        if kind == "kb":
            items = await cloud.knowledge_options()
            return _ok({"items": items, "total": len(items)})
        if kind == "mcp":
            items = [_connector_view(r)
                     for r in db.query("SELECT * FROM mcp_connectors WHERE status=1")]
            return _ok({"items": items, "total": len(items)})
        if kind == "skill":
            items = [{"id": r["id"], "name": r["name"], "code": r["code"],
                      "description": r["description"]}
                     for r in db.query("SELECT * FROM local_skills WHERE status=1")]
            return _ok({"items": items, "total": len(items)})
        if kind == "tool":
            items = await cloud.options("tool")
            return _ok({"items": items, "total": len(items)})
        return _err(400, f"未知能力类型: {kind}")
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


# ==================== 连接器 & MCP ====================

_MISSING = object()


def _body_field(body: dict, *names: str):
    """按候选键名取 body 里第一个显式给出的值（区分「没传」与「传了空」）。"""
    for name in names:
        if name in body and body.get(name) is not None:
            return body.get(name)
    return _MISSING


def _soft_json(raw, default):
    """JSON 文本/已解析对象宽容解析（云端列表接口的 args/env 是 JSON 字符串）。"""
    if raw is None or raw == "":
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(str(raw))
    except (ValueError, TypeError):
        try:
            return ast.literal_eval(str(raw))
        except (ValueError, SyntaxError):
            return default


def _connector_view(r: dict) -> dict:
    """连接器行 → 下发给前端的形状：绝不下发 auth_secret_json，auth_config 已脱敏。"""
    cfg = mcp_auth.soft_loads(r.get("auth_config_json"))
    return {
        "id": r.get("id"),
        "name": r.get("name") or "",
        "type": r.get("type") or mcp_auth.TYPE_STREAMABLE_HTTP,
        "url": r.get("url") or "",
        "command": r.get("command") or "",
        "args": _soft_json(r.get("args_json"), []),
        "env": _soft_json(r.get("env_json"), {}),
        "description": r.get("description") or "",
        "status": bool(r.get("status")),
        "source": r.get("source") or "local",
        "cloudId": r.get("cloud_id"),
        "authType": mcp_auth.norm_auth(r.get("auth_type")),
        "authScope": mcp_auth.norm_scope(r.get("auth_scope")),
        "authConfig": mcp_auth.public_config(cfg),
        "authConfigured": bool(mcp_auth.soft_loads(r.get("auth_secret_json"))),
        "created_at": r.get("created_at"),
        "updated_at": r.get("updated_at"),
    }


def _cloud_save_payload(row: dict) -> dict:
    """本地连接器行 → 云端 McpServerSaveRequest（创建/修改共用）。"""
    name = str(row.get("name") or "").strip()
    if not name:
        raise ValueError("连接器名称不能为空")
    if len(name) > 128:
        raise ValueError("连接器名称不能超过 128 字")
    type_ = mcp_auth.norm_type(row.get("type"))
    if type_ not in mcp_auth.TRANSPORT_TYPES:
        raise ValueError(f"不支持的连接类型: {row.get('type')}")
    desc = str(row.get("description") or "").strip()
    if not desc:
        raise ValueError("填写描述后才能同步到云端（云端必填：智能体靠它判断何时调用）")
    if len(desc) > 500:
        raise ValueError("描述不能超过 500 字")
    body: dict = {"name": name, "type": type_, "description": desc,
                  "status": bool(row.get("status", 1))}
    if type_ == mcp_auth.TYPE_STDIO:
        command = str(row.get("command") or "").strip()
        if not command:
            raise ValueError("STDIO 启动命令不能为空")
        body["command"] = command[:255]
        args_val = _soft_json(row.get("args_json", row.get("args")), [])
        if isinstance(args_val, list) and args_val:
            args_text = json.dumps(args_val, ensure_ascii=False)
            if len(args_text) > 1000:
                raise ValueError("启动参数 JSON 超过云端 1000 字上限")
            body["args"] = args_text
        env_val = _soft_json(row.get("env_json", row.get("env")), {})
        if isinstance(env_val, dict) and env_val:
            env_text = json.dumps(env_val, ensure_ascii=False)
            if len(env_text) > 1000:
                raise ValueError("环境变量 JSON 超过云端 1000 字上限")
            body["env"] = env_text
    else:
        url = str(row.get("url") or "").strip()
        if url:
            if len(url) > 500:
                raise ValueError("连接地址不能超过 500 字")
            body["url"] = url
    auth_type = mcp_auth.norm_auth(row.get("auth_type"))
    auth_scope = mcp_auth.norm_scope(row.get("auth_scope"))
    cfg = mcp_auth.soft_loads(row.get("auth_config_json"))
    # hasClientSecret 是云端下发时的只读标记，回传前剔掉（loginEnv 的 *** 云端按旧值回填）
    cfg_clean = {k: v for k, v in cfg.items() if k != "hasClientSecret"}
    if auth_type in (mcp_auth.AUTH_OAUTH, mcp_auth.AUTH_DEVICE, mcp_auth.AUTH_CLI):
        auth_scope = mcp_auth.SCOPE_USER
    if auth_type == mcp_auth.AUTH_NONE:
        auth_scope = mcp_auth.SCOPE_SHARED
        cfg_clean = {}
    body["auth_type"] = auth_type
    body["auth_scope"] = auth_scope
    body["auth_config"] = cfg_clean
    if auth_type == mcp_auth.AUTH_STATIC and auth_scope == mcp_auth.SCOPE_SHARED:
        secret = mcp_auth.soft_loads(row.get("auth_secret_json"))
        if secret:
            body["auth_secret"] = secret
    return body


@router.get("/connectors")
async def list_connectors():
    items = []
    for r in db.query("SELECT * FROM mcp_connectors ORDER BY id DESC"):
        item = _connector_view(r)
        # 本地连接器（未关联云端）附一份认证状态：前端据此画徽标（云端的走 /cli-states）
        if not r.get("cloud_id") and item["authType"] != mcp_auth.AUTH_NONE:
            item["authState"] = mcp_auth.local_auth_status(r)
        items.append(item)
    return _ok({"items": items})


@router.post("/connectors")
async def save_connector(body: dict):
    name = str(body.get("name") or "").strip()
    if not name:
        return _err(400, "连接器名称不能为空")
    ts = db.now()
    cid = body.get("id")
    existing = None
    if cid:
        existing = db.query_one("SELECT * FROM mcp_connectors WHERE id=?", (cid,))
        if not existing:
            return _err(404, "连接器不存在")
        if existing.get("source") == "builtin":
            # 内置连接器只允许切换启停：名称/命令等由版本维护，不允许被表单改坏
            db.execute("UPDATE mcp_connectors SET status=?, updated_at=? WHERE id=?",
                       (1 if body.get("status", True) else 0, ts, cid))
            row = db.query_one("SELECT * FROM mcp_connectors WHERE id=?", (cid,))
            return _ok(_connector_view(row), "已保存")
    old = existing or {}
    raw_type = _body_field(body, "type")
    if raw_type is _MISSING:
        type_ = mcp_auth.norm_type(old.get("type") or mcp_auth.TYPE_STREAMABLE_HTTP)
    else:
        type_ = mcp_auth.norm_type(raw_type)
    if type_ not in mcp_auth.TRANSPORT_TYPES:
        return _err(400, f"不支持的连接类型: {raw_type}（可选 {'/'.join(mcp_auth.TRANSPORT_TYPES)}）")
    url_val = _body_field(body, "url")
    if url_val is _MISSING:
        url = str(old.get("url") or "").strip()
    else:
        url = str(url_val or "").strip()
    cmd_val = _body_field(body, "command")
    if cmd_val is _MISSING:
        command = str(old.get("command") or "").strip()
    else:
        command = str(cmd_val or "").strip()
    desc_val = _body_field(body, "description")
    if desc_val is _MISSING:
        description = str(old.get("description") or "").strip()
    else:
        description = str(desc_val or "").strip()
    status_val = _body_field(body, "status")
    if status_val is _MISSING:
        status = int(old.get("status", 1)) if existing else 1
    else:
        status = 1 if status_val else 0

    args_val = _body_field(body, "args")
    if args_val is _MISSING:
        args_val = _soft_json(old.get("args_json"), []) if existing else []
    if isinstance(args_val, str):
        try:
            args_val = json.loads(args_val) if args_val.strip() else []
        except ValueError:
            return _err(400, "启动参数必须是 JSON 数组")
    if not isinstance(args_val, list):
        return _err(400, "启动参数必须是 JSON 数组")
    env_val = _body_field(body, "env")
    if env_val is _MISSING:
        env_val = _soft_json(old.get("env_json"), {}) if existing else {}
    if isinstance(env_val, str):
        try:
            env_val = json.loads(env_val) if env_val.strip() else {}
        except ValueError:
            return _err(400, "环境变量必须是 JSON 对象")
    if not isinstance(env_val, dict):
        return _err(400, "环境变量必须是 JSON 对象")

    old_cfg = mcp_auth.soft_loads(old.get("auth_config_json"))
    old_secret = mcp_auth.soft_loads(old.get("auth_secret_json"))
    auth_val = _body_field(body, "authType", "auth_type")
    if auth_val is not _MISSING:
        auth_type = mcp_auth.norm_auth(auth_val)
        cfg_val = _body_field(body, "authConfig", "auth_config")
        raw_cfg = old_cfg if cfg_val is _MISSING else cfg_val
        scope_val = _body_field(body, "authScope", "auth_scope")
        raw_scope = (old.get("auth_scope") or mcp_auth.SCOPE_SHARED
                     if scope_val is _MISSING else scope_val)
        try:
            checked = mcp_auth.normalize_connector_auth(type_, auth_type, raw_cfg, raw_scope,
                                                        bool(url), old_cfg=old_cfg)
        except mcp_auth.McpAuthError as e:
            return _err(400, str(e))
        auth_type = checked["authType"]
        auth_cfg = checked["authConfig"]
        auth_scope = checked["authScope"]
    else:
        auth_type = mcp_auth.norm_auth(old.get("auth_type"))
        auth_scope = mcp_auth.norm_scope(old.get("auth_scope"))
        auth_cfg = old_cfg

    values_val = _body_field(body, "authValues", "auth_values")
    if auth_type == mcp_auth.AUTH_STATIC:
        secret = old_secret
        if values_val is not _MISSING:
            if isinstance(values_val, str):
                try:
                    values_val = mcp_auth.parse_obj(values_val, "凭证取值")
                except mcp_auth.McpAuthError as e:
                    return _err(400, str(e))
            if not isinstance(values_val, dict):
                return _err(400, "凭证取值必须是 JSON 对象")
            clean = mcp_auth.clean_static_values(values_val)
            if clean:
                missing = mcp_auth.missing_static_fields(auth_cfg, clean)
                if missing:
                    return _err(400, f"凭证字段未填写：{'、'.join(missing)}")
                secret = clean
    else:
        secret = {}

    candidate = {
        "name": name, "type": type_, "url": url, "command": command,
        "args_json": db.jdump(args_val), "env_json": db.jdump(env_val),
        "description": description, "status": status,
        "auth_type": auth_type, "auth_scope": auth_scope,
        "auth_config_json": db.jdump(auth_cfg), "auth_secret_json": db.jdump(secret),
    }
    # 已关联云端的连接器：保存默认先推云端（保持配置互通），失败不落本地；
    # 「保存并同步」场景传 syncCloud=false 由 push-cloud 单独推，避免推两次
    sync_cloud = True
    for key in ("syncCloud", "sync_cloud"):
        if key in body and body.get(key) is not None:
            sync_cloud = bool(body.get(key))
    if existing and existing.get("cloud_id") and sync_cloud:
        try:
            payload = _cloud_save_payload(candidate)
        except ValueError as e:
            return _err(400, str(e))
        try:
            await CloudClient().mcp_server_modify(int(existing["cloud_id"]), payload)
        except CloudError as e:
            return _err(400, f"云端保存失败：{e}")

    if existing:
        db.execute(
            "UPDATE mcp_connectors SET name=?,type=?,url=?,command=?,args_json=?,env_json=?,"
            "description=?,status=?,auth_type=?,auth_scope=?,auth_config_json=?,auth_secret_json=?,"
            "updated_at=? WHERE id=?",
            (name, type_, url, command, db.jdump(args_val), db.jdump(env_val), description,
             status, auth_type, auth_scope, db.jdump(auth_cfg), db.jdump(secret), ts,
             existing["id"]))
        row_id = int(existing["id"])
    else:
        row_id = db.execute(
            "INSERT INTO mcp_connectors(name,type,url,command,args_json,env_json,description,status,"
            "auth_type,auth_scope,auth_config_json,auth_secret_json,source,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (name, type_, url, command, db.jdump(args_val), db.jdump(env_val), description,
             status, auth_type, auth_scope, db.jdump(auth_cfg), db.jdump(secret), "local", ts, ts))
    row = db.query_one("SELECT * FROM mcp_connectors WHERE id=?", (row_id,))
    return _ok(_connector_view(row), "已保存")


@router.delete("/connectors/{connector_id}")
async def delete_connector(connector_id: int):
    row = db.query_one("SELECT * FROM mcp_connectors WHERE id=?", (connector_id,))
    if row and row.get("source") == "builtin":
        return _err(400, "内置连接器不可删除，可停用")
    db.execute("DELETE FROM mcp_connectors WHERE id=?", (connector_id,))
    return _ok(message="已删除")


@router.post("/connectors/sync-cloud")
async def sync_cloud_connectors():
    """从云端拉取同账号 MCP 连接器：拉管理页全量字段（含 url/认证配置）按 cloud_id 幂等 upsert。"""
    try:
        cloud = CloudClient()
        try:
            rows = await cloud.mcp_connectors_page(1, 200)
        except CloudError as e:
            # 云端分页口不可用（老版本）时退回摘要口，至少名字/认证方式能同步
            log.warning("cloud mcp page failed, fallback to options: %s", e)
            rows = await cloud.options("mcp")
        ts = db.now()
        pulled = 0
        for r in rows:
            cid = r.get("id")
            if not cid:
                continue
            name = str(r.get("name") or "").strip()
            if not name:
                continue
            # options 摘要没有 authScope/authConfig：此时只更新基础字段，不洗掉本地已有认证配置
            full = ("authScope" in r) or ("authConfig" in r) or ("auth_config" in r)
            type_ = mcp_auth.norm_type(r.get("type"))
            desc = str(r.get("description") or "")
            auth_type = mcp_auth.norm_auth(r.get("authType") or r.get("auth_type"))
            existing = db.query_one(
                "SELECT * FROM mcp_connectors WHERE cloud_id=? AND source='cloud' "
                "ORDER BY id LIMIT 1", (cid,))
            if not full:
                if existing:
                    db.execute(
                        "UPDATE mcp_connectors SET name=?,type=?,auth_type=?,description=?,"
                        "updated_at=? WHERE id=?",
                        (name, type_, auth_type, desc, ts, existing["id"]))
                else:
                    db.execute(
                        "INSERT INTO mcp_connectors(name,type,url,command,args_json,env_json,"
                        "auth_type,auth_scope,auth_config_json,auth_secret_json,description,status,"
                        "source,cloud_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (name, type_, "", "", "[]", "{}", auth_type, mcp_auth.SCOPE_SHARED,
                         "{}", "{}", desc, 1, "cloud", int(cid), ts, ts))
                pulled += 1
                continue
            auth_scope = mcp_auth.norm_scope(r.get("authScope") or r.get("auth_scope"))
            if auth_type == mcp_auth.AUTH_NONE:
                auth_scope = mcp_auth.SCOPE_SHARED
            raw_cfg = r.get("authConfig") if r.get("authConfig") is not None \
                else r.get("auth_config")
            cfg = raw_cfg if isinstance(raw_cfg, dict) else mcp_auth.soft_loads(raw_cfg)
            url = str(r.get("url") or "").strip()
            url_hidden = bool(r.get("urlHidden"))
            command = str(r.get("command") or "")
            args_val = _soft_json(r.get("args"), [])
            if not isinstance(args_val, list):
                args_val = []
            env_val = _soft_json(r.get("env"), {})
            if not isinstance(env_val, dict):
                env_val = {}
            status = 1 if r.get("status", True) else 0
            if existing:
                # 地址没下发（非创建人/非管理员）时保留本地旧值，不能拿空串洗掉
                final_url = str(existing.get("url") or "") if (url_hidden or not url) else url
                db.execute(
                    "UPDATE mcp_connectors SET name=?,type=?,url=?,command=?,args_json=?,"
                    "env_json=?,auth_type=?,auth_scope=?,auth_config_json=?,description=?,"
                    "status=?,updated_at=? WHERE id=?",
                    (name, type_, final_url, command, db.jdump(args_val), db.jdump(env_val),
                     auth_type, auth_scope, db.jdump(cfg), desc, status, ts, existing["id"]))
            else:
                db.execute(
                    "INSERT INTO mcp_connectors(name,type,url,command,args_json,env_json,auth_type,"
                    "auth_scope,auth_config_json,auth_secret_json,description,status,source,cloud_id,"
                    "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (name, type_, "" if url_hidden else url, command,
                     db.jdump(args_val), db.jdump(env_val), auth_type, auth_scope, db.jdump(cfg),
                     "{}", desc, status, "cloud", int(cid), ts, ts))
            pulled += 1
        return _ok({"pulled": pulled}, f"已同步 {pulled} 个云端连接器")
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


# ==================== CLI 托管连接器现场认证（代理云端沙箱） ====================

@router.post("/connectors/cli-states")
async def connectors_cli_states():
    """云端 MCP 的认证状态快照（cloudId → authorized/expired/expiresAt）。

    列表页与认证弹窗共用：弹窗打开先查这里，已认证就直接展示成功态，
    不再盲目 connect（云端 connect 对已认证连接会撤旧凭证起新登录）。
    """
    try:
        rows = await CloudClient().options("mcp")
        out = {}
        for r in rows:
            cid = r.get("id")
            if cid is None:
                continue
            out[str(cid)] = {
                "authorized": bool(r.get("authorized")),
                "expired": bool(r.get("authExpired") or r.get("expired")),
                "expiresAt": r.get("authExpiresAt") or r.get("expiresAt"),
            }
        return _ok(out)
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))

def _cloud_mcp_id(connector_id: int):
    """把本地连接器 id 解成云端 mcp_id；不存在/未关联云端时返回 (None, 错误体)。"""
    row = db.query_one("SELECT * FROM mcp_connectors WHERE id=?", (connector_id,))
    if not row:
        return None, _err(404, "连接器不存在")
    if not row.get("cloud_id"):
        return None, _err(400, "该连接器尚未关联云端，请先「保存并同步到云端」")
    return int(row["cloud_id"]), None


@router.post("/connectors/{connector_id}/cli-connect")
async def connector_cli_connect(connector_id: int, body: dict = None):
    mcp_id, err = _cloud_mcp_id(connector_id)
    if err:
        return err
    body = body or {}
    try:
        data = await CloudClient().mcp_cli_connect(
            mcp_id, str(body.get("sessionId") or ""), bool(body.get("force")))
        return _ok(data)
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/connectors/{connector_id}/cli-poll")
async def connector_cli_poll(connector_id: int, body: dict = None):
    mcp_id, err = _cloud_mcp_id(connector_id)
    if err:
        return err
    body = body or {}
    try:
        return _ok(await CloudClient().mcp_cli_poll(mcp_id, str(body.get("sessionId") or "")))
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/connectors/{connector_id}/cli-logout")
async def connector_cli_logout(connector_id: int, body: dict = None):
    mcp_id, err = _cloud_mcp_id(connector_id)
    if err:
        return err
    body = body or {}
    try:
        return _ok(await CloudClient().mcp_cli_logout(mcp_id, str(body.get("sessionId") or "")))
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


# ==================== 连接器认证代理（本地 STATIC / 云端统一认证） ====================

def _connector_row(connector_id: int):
    return db.query_one("SELECT * FROM mcp_connectors WHERE id=?", (connector_id,))


@router.post("/connectors/{connector_id}/auth-connect")
async def connector_auth_connect(connector_id: int, body: dict = None):
    """发起现场认证：云端连接代理 /workflow/mcp-auth/{id}/connect；本地只支持 NONE/STATIC。"""
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    auth_type = mcp_auth.norm_auth(row.get("auth_type"))
    if auth_type == mcp_auth.AUTH_NONE:
        return _ok({"mode": "NONE", "authorized": True})
    try:
        if row.get("cloud_id"):
            redirect_uri = str((body or {}).get("redirectUri") or "")
            return _ok(await CloudClient().mcp_auth_connect(int(row["cloud_id"]), redirect_uri))
        if auth_type == mcp_auth.AUTH_STATIC:
            return _ok({"mode": "STATIC", **mcp_auth.local_auth_status(row)})
        return _err(400, "本地连接器不支持 OAUTH/DEVICE/CLI 认证（需要云端授权回调或沙箱），"
                         "请先「保存并同步到云端」后再认证")
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.get("/connectors/{connector_id}/auth-status")
async def connector_auth_status(connector_id: int):
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    try:
        if row.get("cloud_id"):
            return _ok(await CloudClient().mcp_auth_status(int(row["cloud_id"])))
        return _ok(mcp_auth.local_auth_status(row))
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/connectors/{connector_id}/auth-poll")
async def connector_auth_poll(connector_id: int):
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    try:
        if row.get("cloud_id"):
            return _ok(await CloudClient().mcp_auth_poll(int(row["cloud_id"])))
        return _ok(mcp_auth.local_auth_status(row))
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/connectors/{connector_id}/auth-values")
async def connector_auth_values(connector_id: int, body: dict = None):
    """保存静态凭证取值（云端代理 /values；本地写 auth_secret_json）。"""
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    values = (body or {}).get("values")
    if not isinstance(values, dict):
        return _err(400, "凭证取值必须是 JSON 对象")
    try:
        if row.get("cloud_id"):
            data = await CloudClient().mcp_auth_values(int(row["cloud_id"]), values)
            return _ok(data, "凭证已保存")
        if mcp_auth.norm_auth(row.get("auth_type")) != mcp_auth.AUTH_STATIC:
            return _err(400, "该连接的认证方式不接受手工填写凭证值，请走连接认证")
        clean = mcp_auth.clean_static_values(values)
        cfg = mcp_auth.soft_loads(row.get("auth_config_json"))
        missing = mcp_auth.missing_static_fields(cfg, clean)
        if missing:
            return _err(400, f"凭证字段未填写：{'、'.join(missing)}")
        db.execute("UPDATE mcp_connectors SET auth_secret_json=?, updated_at=? WHERE id=?",
                   (db.jdump(clean), db.now(), connector_id))
        return _ok({"authorized": True, "missingFields": [],
                    "authScope": mcp_auth.norm_scope(row.get("auth_scope"))}, "凭证已保存")
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/connectors/{connector_id}/auth-logout")
async def connector_auth_logout(connector_id: int):
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    if mcp_auth.norm_auth(row.get("auth_type")) == mcp_auth.AUTH_NONE:
        return _err(400, "该连接未配置认证，无需断开")
    try:
        if row.get("cloud_id"):
            await CloudClient().mcp_auth_revoke(int(row["cloud_id"]))
            return _ok(message="已断开认证")
        db.execute("UPDATE mcp_connectors SET auth_secret_json='{}', updated_at=? WHERE id=?",
                   (db.now(), connector_id))
        return _ok(message="已断开认证")
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/connectors/auth-discover")
async def connector_auth_discover(body: dict):
    """OAUTH/DEVICE 表单的「发现端点」：代理云端 /workflow/mcp-auth/discover。"""
    try:
        cfg_raw = _body_field(body, "authConfig", "auth_config")
        cfg = {} if cfg_raw is _MISSING else mcp_auth.parse_obj(cfg_raw, "认证配置")
        data = await CloudClient().mcp_auth_discover(
            str(body.get("url") or ""),
            str(body.get("authType") or body.get("auth_type") or "OAUTH"), cfg)
        return _ok(data)
    except (mcp_auth.McpAuthError, CloudError, ValueError) as e:
        return _err(400, str(e))


# ==================== 保存并同步到云端 / 测试连接 ====================

@router.post("/connectors/{connector_id}/push-cloud")
async def connector_push_cloud(connector_id: int):
    """把本地连接器保存到云端（无 cloud_id 新建，有则修改），成功后回填关联。"""
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    if row.get("source") == "builtin":
        return _err(400, "内置连接器无需同步到云端")
    try:
        payload = _cloud_save_payload(row)
    except (ValueError, mcp_auth.McpAuthError) as e:
        return _err(400, str(e))
    try:
        cloud = CloudClient()
        cloud_id = row.get("cloud_id")
        if cloud_id:
            await cloud.mcp_server_modify(int(cloud_id), payload)
        else:
            data = await cloud.mcp_server_create(payload)
            cloud_id = int((data or {}).get("id") or 0) if isinstance(data, dict) else 0
            if not cloud_id:
                return _err(400, "云端未返回新建连接 id")
        db.execute("UPDATE mcp_connectors SET cloud_id=?, source='cloud', updated_at=? WHERE id=?",
                   (int(cloud_id), db.now(), connector_id))
        return _ok({"cloudId": int(cloud_id)}, "已同步到云端")
    except CloudError as e:
        return _err(400, str(e))
    except Exception as e:  # noqa: BLE001
        return _err(400, str(e))


@router.post("/connectors/test")
async def test_connector_form(body: dict):
    """编辑/新增表单里的「测试连接」（未保存）：本地 SDK 真握手；云端关联连接可回退云探测。"""
    type_ = body.get("type") or mcp_auth.TYPE_STREAMABLE_HTTP
    name = str(body.get("name") or "").strip() or None
    result = await mcp_client.test_params(
        name=name, type_=type_, url=str(body.get("url") or "").strip() or None,
        command=str(body.get("command") or "").strip() or None,
        args=body.get("args"), env=body.get("env"),
        auth_type=body.get("authType", body.get("auth_type")),
        auth_config=body.get("authConfig", body.get("auth_config")),
        auth_values=body.get("authValues", body.get("auth_values")),
        auth_scope=body.get("authScope", body.get("auth_scope")),
    )
    cloud_id = body.get("cloudId") or body.get("cloud_id")
    if not result.get("success") and not result.get("authRequired") and cloud_id:
        # 云端内网地址本地连不上时，借云端 test-params 再探一次（不落库）
        try:
            cfg_raw = body.get("authConfig", body.get("auth_config"))
            cfg = cfg_raw if isinstance(cfg_raw, dict) else mcp_auth.soft_loads(cfg_raw)
            args_text = body.get("args")
            if args_text is not None and not isinstance(args_text, str):
                args_text = json.dumps(args_text, ensure_ascii=False)
            env_text = body.get("env")
            if env_text is not None and not isinstance(env_text, str):
                env_text = json.dumps(env_text, ensure_ascii=False)
            cloud = CloudClient()
            cloud_res = await cloud.mcp_server_test_params({
                "name": name, "type": type_, "url": body.get("url") or None,
                "command": body.get("command") or None, "args": args_text, "env": env_text,
                "auth_type": body.get("authType", body.get("auth_type")),
                "auth_config": cfg or None,
                "auth_values": body.get("authValues", body.get("auth_values")),
                "auth_scope": body.get("authScope", body.get("auth_scope")),
            })
            if isinstance(cloud_res, dict) and cloud_res.get("success"):
                # 云端 test-params 只回 toolCount 不回清单：补一次工具列表把详情带给表单
                if not cloud_res.get("tools"):
                    try:
                        tools = await cloud.mcp_tools(int(cloud_id))
                        cloud_res["tools"] = tools
                        cloud_res["toolCount"] = len(tools)
                    except Exception as te:  # noqa: BLE001
                        log.warning("cloud test-params attach tools failed: %s", te)
                return _ok(cloud_res)
        except Exception as e:  # noqa: BLE001
            log.warning("cloud test-params fallback failed: %s", e)
    return _ok(result)


@router.post("/connectors/{connector_id}/test")
async def test_saved_connector(connector_id: int):
    """已保存连接器的「测试连接」：云端关联优先走云端 test-connection，失败回退本地直连。"""
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    if row.get("source") == "builtin":
        return _err(400, "内置连接器无需测试连接")
    cloud_err = None
    if row.get("cloud_id"):
        try:
            data = await CloudClient().mcp_server_test_by_id(int(row["cloud_id"]))
            if isinstance(data, dict) and (data.get("success") or data.get("errorMessage")):
                return _ok(data)
        except Exception as e:  # noqa: BLE001
            cloud_err = e
    try:
        local = await mcp_client.probe(row, timeout=10.0)
        if local.get("success") or cloud_err is None:
            return _ok(local)
        return _err(400, str(cloud_err))
    except Exception as e:  # noqa: BLE001
        if cloud_err is not None:
            return _err(400, str(cloud_err))
        return _err(400, mcp_client.format_error(e))


@router.get("/connectors/{connector_id}/tools")
async def connector_tools(connector_id: int):
    """已保存连接器的「测试连接 + 工具清单」：tools/list 本身就是一次真握手。

    云端关联连接优先走云端 tools（云端拿得到 USER 档凭证/沙箱登录态），
    云端失败或本地连接则本地直连；回执带工具数量、耗时与每个工具的 inputSchema。
    """
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    if row.get("source") == "builtin":
        return _err(400, "内置连接器由电脑操控引擎提供工具，无需在线探测")
    start = time.perf_counter()
    cloud_err = None
    items = None
    if row.get("cloud_id"):
        try:
            items = await CloudClient().mcp_tools(int(row["cloud_id"]))
        except Exception as e:  # noqa: BLE001
            cloud_err = e
    if items is None:
        try:
            items = await mcp_client.list_tools(row)
        except Exception as e:  # noqa: BLE001
            if cloud_err is not None:
                return _err(400, str(cloud_err))
            return _err(400, mcp_client.format_error(e))
    return _ok({
        "items": items,
        "total": len(items),
        "responseTime": int((time.perf_counter() - start) * 1000),
    })


@router.post("/connectors/{connector_id}/call-tool")
async def connector_call_tool(connector_id: int, body: dict = None):
    """调用已保存连接器的一个工具（MCP tools/call）：云端关联优先走云端，失败回退本地直连。

    云端把工具返回的 isError 报成 ApiResponse.code=500（CloudError.code=500），
    这里翻回 {isError:true, content:...} 与本地同形状；认证/参数等业务错误仍按 400 抛出。
    """
    row = _connector_row(connector_id)
    if not row:
        return _err(404, "连接器不存在")
    if row.get("source") == "builtin":
        return _err(400, "内置连接器由电脑操控引擎提供工具，暂不支持在此调用测试")
    payload = body or {}
    tool_name = str(payload.get("toolName") or payload.get("tool_name") or "").strip()
    if not tool_name:
        return _err(400, "缺少工具名称")
    arguments = payload.get("arguments")
    if arguments is None:
        arguments = payload.get("args")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return _err(400, "调用参数必须是 JSON 对象")
    cloud_err = None
    if row.get("cloud_id"):
        try:
            data = await CloudClient().mcp_call_tool(int(row["cloud_id"]), tool_name, arguments)
            return _ok(data if isinstance(data, dict) else {})
        except CloudError as e:
            if getattr(e, "code", None) == 500:
                return _ok({"isError": True, "content": str(e), "urls": [],
                            "structured": None})
            cloud_err = e
        except Exception as e:  # noqa: BLE001
            cloud_err = e
    try:
        result = await asyncio.wait_for(
            mcp_client.call_tool(row, tool_name, arguments), timeout=90.0)
        return _ok(result)
    except asyncio.TimeoutError:
        if cloud_err is not None:
            return _err(400, str(cloud_err))
        return _err(400, "工具调用超时（90s）：服务端未在时限内返回")
    except Exception as e:  # noqa: BLE001
        if cloud_err is not None:
            return _err(400, str(cloud_err))
        return _err(400, mcp_client.format_error(e))
