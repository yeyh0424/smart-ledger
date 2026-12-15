# -*- coding: utf-8 -*-
"""每日上限巡检：扫描所有设了月上限的账号，检查当月支出占比，
达到 80%/100% 生成/刷新站内提醒（幂）。由 DClawScheduler 每日任务调用。
用法：python -X utf8 daily_limit_check.py
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402  复用生产配置与数据库（import 不启动服务）


def main():
    server.init_db()
    month = datetime.now(server.BJT).strftime("%Y-%m")
    with server._db_lock, server.db() as conn:
        users = conn.execute(
            "SELECT id,username,nickname,monthly_limit FROM users WHERE monthly_limit IS NOT NULL"
        ).fetchall()
    warned, dangered, ok = [], [], 0
    for u in users:
        a = server.check_limit(u["id"], month)
        if a is None:
            ok += 1
        elif a["level"] == "danger":
            dangered.append("%s(%s) %.1f%% %.2f/%.2f" % (
                u["nickname"] or u["username"], u["username"],
                a["percent"], a["total"], a["monthlyLimit"]))
        else:
            warned.append("%s(%s) %.1f%% %.2f/%.2f" % (
                u["nickname"] or u["username"], u["username"],
                a["percent"], a["total"], a["monthlyLimit"]))
    print("月份:", month)
    print("设上限账号:", len(users), "| 正常:", ok, "| 预警(>=80%):", len(warned), "| 超支(>=100%):", len(dangered))
    for line in warned:
        print("WARN", line)
    for line in dangered:
        print("DANGER", line)
    if not users:
        print("当前没有设置月上限的账号")


if __name__ == "__main__":
    main()