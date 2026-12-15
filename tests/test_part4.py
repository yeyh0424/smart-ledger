# -*- coding: utf-8 -*-
"""第四部分回归：每月自动结算 / 月报告 / 重新结算 / 隔离。
须对测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
LEDGER_SETTLE_INTERVAL=2（加速自动结算线程以便验证）
"""
import json
import os
import sqlite3
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from urllib.parse import quote

BASE = "http://127.0.0.1:8899"
BJT = timezone(timedelta(hours=8))
PASSED = []
FAILED = []


def month_shift(n):
    """当前月往前推 n 个月，YYYY-MM。"""
    d = datetime.now(BJT).replace(day=1)
    for _ in range(n):
        d = (d - timedelta(days=1)).replace(day=1)
    return d.strftime("%Y-%m")


CUR = month_shift(0)
PREV = month_shift(1)
PREV2 = month_shift(2)
PREV3 = month_shift(3)
PREV4 = month_shift(4)
_y, _m = int(CUR[:4]), int(CUR[5:7])
NEXT = "%04d-%02d" % (_y + 1, 1) if _m == 12 else "%04d-%02d" % (_y, _m + 1)


def req(method, path, body=None, cookie=None, ctype="application/json", raw=False):
    r = urllib.request.Request(BASE + quote(path, safe="/?&=%"), method=method)
    r.add_header("Content-Type", ctype)
    if cookie:
        r.add_header("Cookie", cookie)
    if body is not None:
        data = body if raw else json.dumps(body).encode()
    else:
        data = None
    try:
        resp = urllib.request.urlopen(r, data, timeout=30)
        return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("  " + detail if detail and not cond else ""))


def jbody(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


def sc(headers):
    v = headers.get("Set-Cookie", "")
    return v.split(";")[0] if v else ""


def add_entry(cookie, month, day, amount, category, method):
    return req("POST", "/api/entries", {
        "amount": amount, "category": category, "payMethod": method,
        "spentAt": "%s-%02dT12:00" % (month, day), "note": "t",
    }, cookie=cookie)


suffix = str(int(time.time()))[-6:]
U1, U2 = "t_u" + suffix, "t_v" + suffix
P = "pass1234abcd"

s, h, b = req("POST", "/api/auth/register", {"username": U1, "password": P})
c1 = sc(h)
check("注册 U1", s == 200 and bool(c1))
time.sleep(10.5)
s, h, b = req("POST", "/api/auth/register", {"username": U2, "password": P})
c2 = sc(h)
check("注册 U2", s == 200 and bool(c2))

# 未登入防护
for m, p in (("GET", "/api/settlements"), ("GET", "/api/settlements/" + PREV),
             ("POST", "/api/settlements/%s/refresh" % PREV)):
    s, _, b = req(m, p)
    check("未登入 %s %s 401" % (m, p), s == 401)

# 造账目：上月 3 笔（35+86.5+12=133.5）、上上月 1 笔 100、本月 1 笔
s, _, b = add_entry(c1, PREV, 5, 35, "餐饮", "微信")
check("上月账目1", s == 200)
eid1 = jbody(b)["entry"]["id"]
add_entry(c1, PREV, 14, 86.5, "购物", "支付宝")
add_entry(c1, PREV, 14, 12, "交通", "现金")
add_entry(c1, PREV2, 10, 100, "餐饮", "微信")
add_entry(c1, CUR, 1, 20, "餐饮", "微信")

# 月份边界
s, _, b = req("GET", "/api/settlements/" + CUR, cookie=c1)
check("当月未结束 400", s == 400)
s, _, b = req("GET", "/api/settlements/2026-13", cookie=c1)
check("非法月份 400", s == 400)
s, _, b = req("GET", "/api/settlements/" + NEXT, cookie=c1)
check("未来月份 400", s == 400)

# 首次查看上月报告 → 按需结算
s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c1)
r = jbody(b)
check("上月报告 200", s == 200, str(r))
check("总额 133.5", r.get("total") == 133.5, str(r.get("total")))
check("笔数 3", r.get("count") == 3)
check("分类榜首购物 86.5", r.get("byCategory", [{}])[0].get("category") == "购物"
      and r["byCategory"][0]["total"] == 86.5)
check("支付方式含支付宝", any(x["method"] == "支付宝" for x in r.get("byMethod", [])))
check("TOP1 金额 86.5", r.get("topEntries", [{}])[0].get("amount") == 86.5)
check("按日聚合 2 天", len(r.get("byDay", [])) == 2)
check("环比上月 100 → +33.5%", r.get("prevTotal") == 100 and r.get("changePct") == 33.5,
      str((r.get("prevTotal"), r.get("changePct"))))
check("日均正确", r.get("dailyAvg") == round(133.5 / r["days"], 2))
check("带结算时间", bool(r.get("settledAt")))

# 列表触发补结算（上上月也应已结算）
s, _, b = req("GET", "/api/settlements", cookie=c1)
months = [x["month"] for x in jbody(b).get("settlements", [])]
check("列表含上月与上上月", PREV in months and PREV2 in months, str(months))
check("列表不含当月", CUR not in months)

# 自动结算线程：新增更早在月账目后，不请求 API，等线程自行结算
add_entry(c1, PREV3, 8, 66, "娱乐", "银行卡")
db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "ledger.db")
auto = False
for _ in range(15):
    time.sleep(1)
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT total FROM settlements s JOIN users u ON u.id=s.user_id"
        " WHERE u.username=? AND s.month=?", (U1, PREV3)).fetchone()
    cur_row = conn.execute(
        "SELECT 1 FROM settlements s JOIN users u ON u.id=s.user_id"
        " WHERE u.username=? AND s.month=?", (U1, CUR)).fetchone()
    conn.close()
    if row:
        auto = True
        break
check("自动结算线程补结算", auto and row[0] == 66)
check("线程不结算当月", cur_row is None)

# 快照冻结与重新结算
s, _, b = req("PUT", "/api/entries/%d" % eid1, {
    "amount": 50, "category": "餐饮", "payMethod": "微信",
    "spentAt": "%s-05T12:00" % PREV, "note": "t",
}, cookie=c1)
check("改账目 200", s == 200)
s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c1)
check("快照仍为旧值 133.5", jbody(b).get("total") == 133.5)
s, _, b = req("POST", "/api/settlements/%s/refresh" % PREV, cookie=c1)
r = jbody(b)
check("重新结算 200 新值 148.5", s == 200 and r.get("total") == 148.5, str(r))
s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c1)
check("重新结算后快照更新", jbody(b).get("total") == 148.5)

# 无账目月份
s, _, b = req("GET", "/api/settlements/" + PREV4, cookie=c1)
check("无账目月份 404", s == 404)
s, _, b = req("POST", "/api/settlements/%s/refresh" % PREV4, cookie=c1)
check("无账目重新结算 404", s == 404)

# 用户隔离
s, _, b = req("GET", "/api/settlements", cookie=c2)
check("U2 列表为空", jbody(b).get("settlements") == [])
s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c2)
check("U2 看他人月份 404", s == 404)
s, _, b = req("POST", "/api/settlements/%s/refresh" % PREV, cookie=c2)
check("U2 重新结算他人月份 404", s == 404)

# 页面
s, h, b = req("GET", "/reports")
check("未登入 /reports 302", s == 302 or (s == 200 and b"auth" in b), str(s))
s, _, b = req("GET", "/reports", cookie=c1)
check("登入 /reports 200", s == 200 and "月度报告".encode() in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)