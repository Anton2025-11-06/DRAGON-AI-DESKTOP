# -*- coding: utf-8 -*-
"""临时脚本：整理截图用的 user-data 副本（只动副本，不动原数据），让 README 截图更干净。"""
import sqlite3
import sys

db = sys.argv[1]
con = sqlite3.connect(db)
cur = con.cursor()

KEEP = {
    8: "科普长文与长输出测试",
    9: "晨报要点整理",
    17: "MCP 连接器排查",
}
keep_ids = list(KEEP)
ph = ",".join("?" for _ in keep_ids)
cur.execute(f"DELETE FROM trace_steps WHERE turn_id IN (SELECT turn_id FROM messages WHERE session_id NOT IN ({ph}))", keep_ids)
cur.execute(f"DELETE FROM chat_queue WHERE session_id NOT IN ({ph})", keep_ids)
cur.execute(f"DELETE FROM sessions WHERE id NOT IN ({ph})", keep_ids)
cur.execute(f"DELETE FROM messages WHERE session_id NOT IN ({ph})", keep_ids)
for sid, title in KEEP.items():
    cur.execute("UPDATE sessions SET title=? WHERE id=?", (title, sid))
cur.execute("UPDATE settings SET value=? WHERE key='permissionMode'", ('"ask"',))
cur.execute("UPDATE settings SET value=? WHERE key='mode'", ('"local"',))
con.commit()
print("cleaned:", cur.execute("SELECT id, title FROM sessions ORDER BY id").fetchall())
con.close()
