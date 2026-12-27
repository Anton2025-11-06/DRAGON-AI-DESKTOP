# -*- coding: utf-8 -*-
"""桌面端 SQLite 持久化（WAL 模式，单连接 + 线程锁）。

表结构与云端 tb_harness_* / tb_orch_* / tb_skill 语义对齐，字段用 camelCase
的 JSON 文本保存，前端与云端协议保持一致。所有读写显式加锁，避免
FastAPI 线程池与 SSE 订阅并发时的 sqlite3 线程限制。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from typing import Any, Optional
from uuid import uuid4

from . import config

_LOCK = threading.RLock()
_CONN: Optional[sqlite3.Connection] = None

TURN_RUNNING = "RUNNING"
TURN_INTERRUPTING = "INTERRUPTING"
TURN_COMPLETED = "COMPLETED"
TURN_FAILED = "FAILED"
TURN_INTERRUPTED = "INTERRUPTED"
TERMINAL_STATUSES = (TURN_COMPLETED, TURN_FAILED, TURN_INTERRUPTED)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  mode TEXT NOT NULL DEFAULT 'local',
  cloud_session_id INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL,
  turn_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT DEFAULT '',
  thinking TEXT,
  tool_calls TEXT DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'RUNNING',
  error TEXT,
  model_name TEXT,
  model_id INTEGER,
  mounts TEXT DEFAULT '{}',
  attachments TEXT DEFAULT '[]',
  artifacts TEXT DEFAULT '[]',
  trace_summary TEXT DEFAULT '{}',
  segments TEXT DEFAULT '[]',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_turn ON messages(turn_id, role);

CREATE TABLE IF NOT EXISTS trace_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  turn_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  span_id TEXT,
  parent_span_id TEXT,
  kind TEXT,
  agent TEXT,
  agent_label TEXT,
  reply_id TEXT,
  iteration INTEGER,
  tool TEXT,
  tool_label TEXT,
  model_name TEXT,
  arguments TEXT,
  thinking TEXT,
  result_text TEXT,
  state TEXT,
  sources TEXT,
  input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  duration_ms INTEGER DEFAULT 0,
  started_at TEXT,
  finished_at TEXT,
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_trace_turn ON trace_steps(turn_id, seq);

CREATE TABLE IF NOT EXISTS local_models (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT 'openai',
  model_name TEXT NOT NULL,
  base_url TEXT DEFAULT '',
  api_key TEXT DEFAULT '',
  supports_function_call INTEGER NOT NULL DEFAULT 1,
  -- 勾了这条 = 它的 base_url/model_name 直接就是 ASR 端点（自建网关、私有化部署用）；
  -- 不勾也能语音：core/asr.py 会借它的 key 打厂商公共 ASR 网关（自动档）
  supports_audio INTEGER NOT NULL DEFAULT 0,
  status INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS local_skills (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  code TEXT NOT NULL UNIQUE,
  description TEXT DEFAULT '',
  category TEXT DEFAULT '',
  path TEXT NOT NULL,
  status INTEGER NOT NULL DEFAULT 1,
  cloud_id INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cloud_skills (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cloud_id INTEGER UNIQUE,
  name TEXT NOT NULL,
  code TEXT DEFAULT '',
  description TEXT DEFAULT '',
  category TEXT DEFAULT '',
  raw_json TEXT DEFAULT '{}',
  synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orch_configs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mode TEXT NOT NULL,
  cloud_id INTEGER,
  name TEXT NOT NULL,
  purpose TEXT DEFAULT '',
  config_json TEXT NOT NULL DEFAULT '{}',
  status INTEGER NOT NULL DEFAULT 1,
  sync_state TEXT NOT NULL DEFAULT 'local',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orch_mode ON orch_configs(mode, id);

CREATE TABLE IF NOT EXISTS mcp_connectors (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'STREAMABLE_HTTP',
  url TEXT DEFAULT '',
  command TEXT DEFAULT '',
  args_json TEXT DEFAULT '[]',
  env_json TEXT DEFAULT '{}',
  auth_type TEXT DEFAULT 'NONE',
  auth_scope TEXT DEFAULT 'SHARED',
  auth_config_json TEXT DEFAULT '{}',
  auth_secret_json TEXT DEFAULT '{}',
  description TEXT DEFAULT '',
  status INTEGER NOT NULL DEFAULT 1,
  source TEXT NOT NULL DEFAULT 'local',
  cloud_id INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  prompt TEXT NOT NULL,
  cron TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  mode TEXT NOT NULL DEFAULT 'local',
  model_id INTEGER,
  mounts_json TEXT DEFAULT '{}',
  orch_mode TEXT DEFAULT 'single',
  orch_config_id INTEGER,
  permission_mode TEXT DEFAULT 'bypass',
  next_run_at TEXT,
  last_run_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL,
  turn_id TEXT,
  status TEXT NOT NULL,
  error TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS agent_states (
  user_key TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  session_key TEXT NOT NULL,
  state_json TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_key, agent_id, session_key)
);

CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  turn_id TEXT NOT NULL,
  tool TEXT NOT NULL,
  arguments TEXT DEFAULT '{}',
  purpose TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'PENDING',
  created_at TEXT NOT NULL,
  decided_at TEXT
);

-- 连续发送对话的排队队列（桌面端独有）：SQLite 持久化，重启不丢排队消息
CREATE TABLE IF NOT EXISTS chat_queue (
  id TEXT PRIMARY KEY,
  session_id INTEGER NOT NULL,
  position INTEGER NOT NULL,
  message TEXT NOT NULL,
  mounts TEXT DEFAULT '{}',
  attachments TEXT DEFAULT '[]',
  model_id INTEGER,
  orch_mode TEXT DEFAULT 'single',
  orch_config_id INTEGER DEFAULT 0,
  mode TEXT NOT NULL DEFAULT 'local',
  cloud_session_id INTEGER,
  status TEXT NOT NULL DEFAULT 'QUEUED',
  turn_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_queue_session ON chat_queue(session_id, position);
"""


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def new_id() -> str:
    return str(uuid4())


# 老库补列：SCHEMA 里的 CREATE TABLE IF NOT EXISTS 对已经建好表的库不生效，
# 升级安装必须显式 ALTER（SQLite 的 ADD COLUMN 不能 IF NOT EXISTS，靠 table_info 判重）
_MIGRATIONS = [
    ("local_models", "supports_audio", "INTEGER NOT NULL DEFAULT 0"),
    ("mcp_connectors", "description", "TEXT DEFAULT ''"),
    # 连接器认证与云端 mcp_auth 同口径：归属/脱敏声明/共享凭证值（绝不下发接口）
    ("mcp_connectors", "auth_scope", "TEXT DEFAULT 'SHARED'"),
    ("mcp_connectors", "auth_config_json", "TEXT DEFAULT '{}'"),
    ("mcp_connectors", "auth_secret_json", "TEXT DEFAULT '{}'"),
    ("messages", "segments", "TEXT DEFAULT '[]'"),
]


def _migrate() -> None:
    for table, column, ddl in _MIGRATIONS:
        cols = {r["name"] for r in _CONN.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            _CONN.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


# 内置连接器：command 列存能力标识，runner._build_mounted 据此展开成本机工具组
BUILTIN_CONNECTOR_COMMAND = "computer_use"


def _seed_builtin_connectors() -> None:
    """补齐内置连接器（幂等）：已存在就不动，保留用户对启停状态的选择。"""
    row = _CONN.execute(
        "SELECT id FROM mcp_connectors WHERE source='builtin' AND command=?",
        (BUILTIN_CONNECTOR_COMMAND,)).fetchone()
    if row:
        return
    ts = now()
    _CONN.execute(
        "INSERT INTO mcp_connectors(name,type,url,command,args_json,env_json,auth_type,"
        "status,source,description,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ("电脑操控", "BUILTIN", "", BUILTIN_CONNECTOR_COMMAND, "[]", "{}", "NONE", 1,
         "builtin",
         "内置电脑操控 MCP：查看/激活窗口、截图、鼠标键盘输入。操作期间屏幕顶部显示绿色提示"
         "「DRAGON-AI正在操作，ESC取消」，按 ESC 可立即取消。",
         ts, ts))


def init_db() -> None:
    global _CONN
    config.ensure_dirs()
    with _LOCK:
        _CONN = sqlite3.connect(str(config.DB_PATH), check_same_thread=False, timeout=30)
        _CONN.row_factory = sqlite3.Row
        _CONN.executescript(SCHEMA)
        # WAL 下 synchronous=NORMAL 不再每次 commit 都 fsync 日志，写吞吐高一个量级；
        # 极端断电最多丢最后几个事务，本地桌面工具场景可接受
        _CONN.execute("PRAGMA synchronous=NORMAL")
        _migrate()
        _seed_builtin_connectors()
        _CONN.commit()


def conn() -> sqlite3.Connection:
    if _CONN is None:
        init_db()
    assert _CONN is not None
    return _CONN


def query(sql: str, params: tuple = ()) -> list[dict]:
    with _LOCK:
        rows = conn().execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def query_one(sql: str, params: tuple = ()) -> Optional[dict]:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = ()) -> int:
    with _LOCK:
        cur = conn().execute(sql, params)
        conn().commit()
        return cur.lastrowid or 0


def execute_many(sql: str, seq: list[tuple]) -> None:
    with _LOCK:
        conn().executemany(sql, seq)
        conn().commit()


def jdump(obj: Any) -> str:
    # 不能写 obj or {}：空列表是 falsy，会被存成 {}，读回来就成了 dict
    return json.dumps(obj if obj is not None else {}, ensure_ascii=False, default=str)


def jload(raw: Any, default: Any = None):
    if raw is None or raw == "":
        return default if default is not None else {}
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return default if default is not None else {}


def as_list(value: Any) -> list:
    """列表字段的读侧兜底：jdump 修之前落库的空列表是 ``{}``，历史行仍会是 dict。"""
    return value if isinstance(value, list) else []


# ==================== 设置 ====================

def get_setting(key: str, default: Any = None) -> Any:
    row = query_one("SELECT value FROM settings WHERE key=?", (key,))
    return jload(row["value"], default) if row else default


def set_setting(key: str, value: Any) -> None:
    execute("INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, jdump(value)))


# ==================== 会话 / 消息 / 轮次 ====================

def _session_dto(row: dict) -> dict:
    return {
        "id": row["id"], "title": row["title"], "status": row["status"],
        "mode": row["mode"], "cloudSessionId": row["cloud_session_id"],
        "createTime": row["created_at"], "updateTime": row["updated_at"],
    }


def _message_dto(row: dict) -> dict:
    summary = jload(row["trace_summary"], {})
    hitl_frame = summary if isinstance(summary, dict) else {}
    return {
        "id": row["id"], "sessionId": row["session_id"], "turnId": row["turn_id"],
        "role": row["role"], "content": row["content"] or "",
        "thinking": row["thinking"], "toolCalls": as_list(jload(row["tool_calls"], [])),
        "status": row["status"], "error": row["error"],
        "modelName": row["model_name"], "modelId": row["model_id"],
        "mounts": jload(row["mounts"], {}),
        "attachments": as_list(jload(row["attachments"], [])),
        "artifacts": as_list(jload(row["artifacts"], [])),
        "traceSummary": summary,
        # 时间线交错片段：老数据为空列表，前端回退「思考→工具→正文」近似还原
        "segments": as_list(jload(row.get("segments"), [])),
        # AskUser 挂起：重开会话时据此还原答题表单（字段与 turn.interrupted 帧一致）
        "question": hitl_frame.get("question"),
        "pendingQuestions": as_list(hitl_frame.get("pendingQuestions")),
        # 仅 single/team 支持跨轮续答；goal/sop 为 False（前端改提示文案）
        "resumable": hitl_frame.get("resumable"),
        "createTime": row["created_at"],
    }


def page_sessions(current: int = 1, size: int = 50, title: Optional[str] = None) -> dict:
    where, params = [], []
    if title:
        where.append("title LIKE ?")
        params.append(f"%{title}%")
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    total = query_one("SELECT COUNT(*) AS c FROM sessions" + cond, tuple(params))["c"]
    rows = query("SELECT * FROM sessions" + cond +
                 " ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                 tuple(params) + (size, (current - 1) * size))
    return {"records": [_session_dto(r) for r in rows],
            "total": total, "current": current, "size": size}


def create_session(title: str = "新会话", mode: str = "local") -> dict:
    ts = now()
    sid = execute("INSERT INTO sessions(title,status,mode,created_at,updated_at)"
                  " VALUES(?,?,?,?,?)", (title, "ACTIVE", mode, ts, ts))
    return _session_dto(query_one("SELECT * FROM sessions WHERE id=?", (sid,)))


def get_session(session_id: int) -> Optional[dict]:
    row = query_one("SELECT * FROM sessions WHERE id=?", (session_id,))
    return _session_dto(row) if row else None


def update_session(session_id: int, changes: dict) -> bool:
    fields = {"title": "title", "status": "status", "mode": "mode",
              "cloudSessionId": "cloud_session_id"}
    sets = [f"{fields[k]}=?" for k in changes if k in fields]
    if not sets:
        return False
    vals = [changes[k] for k in changes if k in fields] + [now(), session_id]
    execute("UPDATE sessions SET " + ",".join(sets) + ",updated_at=? WHERE id=?", tuple(vals))
    return True


def delete_session(session_id: int) -> bool:
    execute("DELETE FROM messages WHERE session_id=?", (session_id,))
    execute("DELETE FROM sessions WHERE id=?", (session_id,))
    return True


def session_messages(session_id: int) -> list[dict]:
    return [_message_dto(r) for r in query(
        "SELECT * FROM messages WHERE session_id=? ORDER BY id", (session_id,))]


def turn_row(turn_id: str, role: str = "ASSISTANT") -> Optional[dict]:
    return query_one("SELECT * FROM messages WHERE turn_id=? AND role=?",
                     (turn_id, role))


def create_turn(session_id: int, message: str, model_id: Optional[int],
                mounts: dict, attachments: list, orch_mode: str = "single",
                orch_config_id: int = 0) -> dict:
    turn_id = new_id()
    ts = now()
    payload = jdump({"modelId": model_id, "mounts": mounts,
                     "orchMode": orch_mode, "orchConfigId": orch_config_id,
                     "attachments": attachments})
    execute("INSERT INTO messages(session_id,turn_id,role,content,status,mounts,"
            "model_id,attachments,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (session_id, turn_id, "USER", message, TURN_COMPLETED,
             payload, model_id, jdump(attachments), ts))
    execute("INSERT INTO messages(session_id,turn_id,role,content,status,mounts,"
            "model_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (session_id, turn_id, "ASSISTANT", "", TURN_RUNNING,
             payload, model_id, ts))
    execute("UPDATE sessions SET updated_at=? WHERE id=?", (ts, session_id))
    return {"turnId": turn_id, "sessionId": session_id}


def delete_turn(turn_id: str) -> None:
    execute("DELETE FROM messages WHERE turn_id=?", (turn_id,))


def interrupt_turn(turn_id: str) -> bool:
    row = turn_row(turn_id)
    if not row or row["status"] != TURN_RUNNING:
        return False
    execute("UPDATE messages SET status=? WHERE turn_id=? AND role='ASSISTANT'",
            (TURN_INTERRUPTING, turn_id))
    return True


def finish_turn(turn_id: str, *, status: str, content: str = "", thinking: str = "",
                tool_calls: Optional[list] = None, artifacts: Optional[list] = None,
                error: Optional[str] = None, model_name: Optional[str] = None,
                trace_summary: Optional[dict] = None,
                segments: Optional[list] = None) -> None:
    execute("UPDATE messages SET status=?, content=?, thinking=?, tool_calls=?, "
            "artifacts=?, error=?, model_name=?, trace_summary=?, segments=? "
            "WHERE turn_id=? AND role='ASSISTANT' AND status NOT IN (?,?,?)",
            (status, content, thinking, jdump(tool_calls or []),
             jdump(artifacts or []), error, model_name, jdump(trace_summary or {}),
             jdump(segments or []),
             turn_id, TURN_COMPLETED, TURN_FAILED, TURN_INTERRUPTED))


_TRACE_FIELDS = ("turn_id", "seq", "span_id", "parent_span_id", "kind", "agent",
                 "agent_label", "reply_id", "iteration", "tool", "tool_label",
                 "model_name", "arguments", "thinking", "result_text", "state",
                 "sources", "input_tokens", "output_tokens", "duration_ms",
                 "started_at", "finished_at", "error")


def _trace_vals(turn_id: str, step: dict) -> list:
    vals = [step.get(f) for f in _TRACE_FIELDS]
    vals[0] = turn_id
    return vals


def insert_trace(turn_id: str, step: dict) -> None:
    cols = ",".join(_TRACE_FIELDS)
    marks = ",".join("?" for _ in _TRACE_FIELDS)
    execute(f"INSERT INTO trace_steps({cols}) VALUES({marks})",
            tuple(_trace_vals(turn_id, step)))


def update_trace(turn_id: str, step: dict) -> None:
    """按 (turn_id, seq) 更新已落库步骤：运行中增量刷新执行明细用。"""
    fields = _TRACE_FIELDS[2:]  # turn_id / seq 作定位键，不参与 SET
    sets = ",".join(f"{f}=?" for f in fields)
    vals = _trace_vals(turn_id, step)[2:]
    execute(f"UPDATE trace_steps SET {sets} WHERE turn_id=? AND seq=?",
            tuple(vals) + (turn_id, step.get("seq")))


def sync_trace_steps(turn_id: str, inserts: list[dict], updates: list[dict]) -> None:
    """批量落库一轮执行明细：整批共用一个事务（一次 commit），
    取代逐步骤 execute() 的逐条提交——多会话并发流式时逐条 fsync 会把事件循环拖死。"""
    if not inserts and not updates:
        return
    cols = ",".join(_TRACE_FIELDS)
    marks = ",".join("?" for _ in _TRACE_FIELDS)
    ins_sql = f"INSERT INTO trace_steps({cols}) VALUES({marks})"
    fields = _TRACE_FIELDS[2:]
    sets = ",".join(f"{f}=?" for f in fields)
    upd_sql = f"UPDATE trace_steps SET {sets} WHERE turn_id=? AND seq=?"
    with _LOCK:
        c = conn()
        try:
            for step in inserts:
                c.execute(ins_sql, tuple(_trace_vals(turn_id, step)))
            for step in updates:
                c.execute(upd_sql, tuple(_trace_vals(turn_id, step)[2:])
                          + (turn_id, step.get("seq")))
            c.commit()
        except Exception:
            c.rollback()
            raise


def get_agent_state(user_key: str, agent_id: str, session_key: str) -> Optional[str]:
    row = query_one(
        "SELECT state_json FROM agent_states WHERE user_key=? AND agent_id=? AND session_key=?",
        (user_key, agent_id, session_key),
    )
    return row["state_json"] if row else None


def upsert_agent_state(user_key: str, agent_id: str, session_key: str, state_json: str) -> None:
    execute(
        "INSERT INTO agent_states(user_key,agent_id,session_key,state_json,updated_at)"
        " VALUES(?,?,?,?,?) ON CONFLICT(user_key,agent_id,session_key)"
        " DO UPDATE SET state_json=excluded.state_json, updated_at=excluded.updated_at",
        (user_key, agent_id, session_key, state_json, now()),
    )


def turn_trace(turn_id: str) -> dict:
    row = turn_row(turn_id)
    steps = query("SELECT * FROM trace_steps WHERE turn_id=? ORDER BY seq", (turn_id,))
    return {"turnId": turn_id,
            "summary": jload(row["trace_summary"], {}) if row else {},
            "steps": steps}


# ==================== 连续发送对话队列 ====================

QUEUE_QUEUED = "QUEUED"
QUEUE_RUNNING = "RUNNING"
QUEUE_GUIDED = "GUIDED"
# 旧版「失败滞留队列等继续」的遗留状态：新版失败不再滞留，仅用于启动清理
QUEUE_FAILED = "FAILED"


def _queue_row(r: dict) -> dict:
    return {
        "id": r["id"], "sessionId": r["session_id"], "position": r["position"],
        "message": r["message"], "mounts": jload(r["mounts"], {}),
        "attachments": jload(r["attachments"], []), "modelId": r["model_id"],
        "orchMode": r["orch_mode"], "orchConfigId": r["orch_config_id"],
        "mode": r["mode"], "cloudSessionId": r["cloud_session_id"],
        "status": r["status"], "turnId": r["turn_id"],
        "createdAt": r["created_at"], "updatedAt": r["updated_at"],
    }


def queue_list(session_id: int) -> list[dict]:
    rows = query("SELECT * FROM chat_queue WHERE session_id=? ORDER BY position, created_at",
                 (session_id,))
    return [_queue_row(r) for r in rows]


def queue_row(queue_id: str) -> Optional[dict]:
    r = query_one("SELECT * FROM chat_queue WHERE id=?", (queue_id,))
    return _queue_row(r) if r else None


def queue_running(session_id: int) -> Optional[dict]:
    r = query_one("SELECT * FROM chat_queue WHERE session_id=? AND status=? "
                  "ORDER BY position LIMIT 1", (session_id, QUEUE_RUNNING))
    return _queue_row(r) if r else None


def queue_by_turn(turn_id: str) -> Optional[dict]:
    r = query_one("SELECT * FROM chat_queue WHERE turn_id=?", (turn_id,))
    return _queue_row(r) if r else None


def queue_insert(session_id: int, message: str, mounts: dict, attachments: list,
                 model_id: Optional[int], orch_mode: str, orch_config_id: int,
                 mode: str, cloud_session_id: Optional[int]) -> dict:
    qid, ts = new_id(), now()
    pos = query_one("SELECT COALESCE(MAX(position),0)+1 AS p FROM chat_queue "
                    "WHERE session_id=?", (session_id,))["p"]
    execute("INSERT INTO chat_queue(id,session_id,position,message,mounts,attachments,"
            "model_id,orch_mode,orch_config_id,mode,cloud_session_id,status,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (qid, session_id, pos, message, jdump(mounts), jdump(attachments),
             model_id, orch_mode, orch_config_id, mode, cloud_session_id,
             QUEUE_QUEUED, ts, ts))
    return queue_row(qid)


def queue_update(queue_id: str, **fields) -> Optional[dict]:
    allowed = {"message": "message", "mounts": "mounts", "attachments": "attachments",
               "model_id": "modelId", "orch_mode": "orchMode",
               "orch_config_id": "orchConfigId", "status": "status",
               "turn_id": "turnId", "position": "position"}
    sets, vals = [], []
    for col, key in allowed.items():
        if key in fields:
            v = fields[key]
            if col in ("mounts", "attachments"):
                v = jdump(v)
            sets.append(f"{col}=?")
            vals.append(v)
    if not sets:
        return queue_row(queue_id)
    sets.append("updated_at=?")
    vals.extend([now(), queue_id])
    execute(f"UPDATE chat_queue SET {','.join(sets)} WHERE id=?", tuple(vals))
    return queue_row(queue_id)


def queue_delete(queue_id: str) -> bool:
    return execute("DELETE FROM chat_queue WHERE id=?", (queue_id,)) > 0


def queue_reorder(session_id: int, ids: list[str]) -> list[dict]:
    ts = now()
    execute_many("UPDATE chat_queue SET position=?, updated_at=? "
                 "WHERE id=? AND session_id=? AND status=?",
                 [(i + 1, ts, qid, session_id, QUEUE_QUEUED) for i, qid in enumerate(ids)])
    return queue_list(session_id)
