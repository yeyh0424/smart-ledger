# -*- coding: utf-8 -*-
"""清理回归/公网/冒烟测试账号（t_u*/t_v*/t_w*/t_x*/pubt*）及其账目、草稿、上传、结算、提醒、分类提醒、周期规则。仅在测试后运行。"""
import os
import shutil
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.environ.get("LEDGER_DB", os.path.join(ROOT, "data", "ledger.db"))
UPLOAD_DIR = os.environ.get("LEDGER_UPLOAD_DIR", os.path.join(ROOT, "data", "uploads"))

c = sqlite3.connect(DB)
print("before:", c.execute("SELECT username,nickname FROM users").fetchall())
ids = [r[0] for r in c.execute("SELECT id FROM users WHERE username LIKE 't_u%' OR username LIKE 't_v%' OR username LIKE 't_w%' OR username LIKE 't_x%' OR username LIKE 'pubt%'")]
ne = nd = nu = 0
for uid in ids:
    ne += c.execute("DELETE FROM entries WHERE user_id=?", (uid,)).rowcount
    nd += c.execute("DELETE FROM drafts WHERE user_id=?", (uid,)).rowcount
    nu += c.execute("DELETE FROM uploads WHERE user_id=?", (uid,)).rowcount
    c.execute("DELETE FROM settlements WHERE user_id=?", (uid,))
    c.execute("DELETE FROM alerts WHERE user_id=?", (uid,))
    c.execute("DELETE FROM cat_alerts WHERE user_id=?", (uid,))
    c.execute("DELETE FROM recurring WHERE user_id=?", (uid,))
    updir = os.path.join(UPLOAD_DIR, str(uid))
    if os.path.isdir(updir):
        shutil.rmtree(updir)
n = c.execute("DELETE FROM users WHERE username LIKE 't_u%' OR username LIKE 't_v%' OR username LIKE 't_w%' OR username LIKE 't_x%' OR username LIKE 'pubt%'").rowcount
c.commit()
c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
print("test entries removed:", ne, "| drafts:", nd, "| uploads:", nu)
print("test users removed:", n)
print("remaining:", c.execute("SELECT COUNT(*) FROM users").fetchone()[0])
c.close()