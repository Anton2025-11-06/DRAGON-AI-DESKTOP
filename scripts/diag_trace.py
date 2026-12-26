# -*- coding: utf-8 -*-
"""临时诊断：查最近失败的工具调用 trace（只读）。"""
import os
import sqlite3
import sys

base = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.environ["APPDATA"], "DRAGON-AI-DESKTOP", "dragon_desktop.db")
c = sqlite3.connect(base)
c.row_factory = sqlite3.Row
rows = c.execute(
    "SELECT turn_id, tool, state, error, substr(result_text,1,260) rt "
    "FROM trace_steps WHERE kind='TOOL' AND state IS NOT NULL "
    "AND lower(state) NOT IN ('success') ORDER BY id DESC LIMIT 14").fetchall()
for r in rows:
    print("=" * 20)
    print(dict(r))
print("---- usage of recent turns ----")
for r in c.execute(
        "SELECT turn_id, substr(trace_summary,1,220) ts FROM messages "
        "WHERE role='ASSISTANT' AND trace_summary LIKE '%toolFailures%' "
        "ORDER BY id DESC LIMIT 5").fetchall():
    print(dict(r))