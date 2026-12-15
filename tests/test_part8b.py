# -*- coding: utf-8 -*-
"""第八轮第二部分回归：多色彩图表（环形图/分类堆叠柱/分类条形）+ 五套主题（含夜间）。
须对测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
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
CUR = datetime.now(BJT).strftime("%Y-%m")


def shift(month, n):
    y, m = int(month[:4]), int(month[5:7])
    t = y * 12 + m - 1 + n
    return "%04d-%02d" % (t // 12, t % 12 + 1)


PREV = shift(CUR, -1)
PASSED = []
FAILED = []


def req(method, path, body=None, cookie=None):
    r = urllib.request.Request(BASE + quote(path, safe="/?&=%"), method=method)
    r.add_header("Content-Type", "application/json")
    if cookie:
        r.add_header("Cookie", cookie)
    data = json.dumps(body).encode() if body is not None else None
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


def add(cookie, amount, day, extra=None):
    body = {"amount": amount, "category": "餐饮", "payMethod": "微信",
            "spentAt": day + "T12:00", "note": "t"}
    if extra:
        body.update(extra)
    return req("POST", "/api/entries", body, cookie=cookie)


def profile_post(cookie, theme="__omit__"):
    body = {"nickname": "主题测试", "email": "", "currency": "CNY", "monthlyLimit": None}
    if theme != "__omit__":
        body["theme"] = theme
    return req("POST", "/api/profile", body, cookie=cookie)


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

# —— 主题持久化 ——
s, _, b = req("GET", "/api/profile", cookie=c1)
check("新账号主题 default", jbody(b).get("theme") == "default")
for t in ("warm", "forest", "violet", "dark"):
    s, _, b = profile_post(c1, t)
    check("主题 " + t + " 保存", s == 200 and jbody(b).get("theme") == t)
s, _, b = req("GET", "/api/profile", cookie=c1)
check("主题随账号持久化", jbody(b).get("theme") == "dark")
s, _, b = profile_post(c1, "pink")
check("非法主题 400", s == 400)
s, _, b = profile_post(c1)
check("不传 theme 保留原值", s == 200 and jbody(b).get("theme") == "dark")
s, _, b = req("GET", "/api/profile", cookie=c2)
check("U2 主题不受影响（隔离）", jbody(b).get("theme") == "default")

# —— 上月铺底：3 天 4 笔 ——
add(c1, 5000, PREV + "-10", {"kind": "income", "category": "工资", "payMethod": "银行卡"})
add(c1, 50, PREV + "-15")
add(c1, 30, PREV + "-15", {"category": "交通", "payMethod": "支付宝"})
add(c1, 200, PREV + "-20", {"category": "购物", "payMethod": "信用卡"})

s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c1)
r = jbody(b)
check("上月报告 200", s == 200)
bd = {x["day"]: x for x in r.get("byDay", [])}
check("byDay 全部含 cats", all("cats" in x for x in r.get("byDay", [])))
check("15 日分类构成 餐饮50+交通30", bd.get("15", {}).get("cats") == {"餐饮": 50.0, "交通": 30.0}, str(bd.get("15")))
check("20 日分类构成 购物200", bd.get("20", {}).get("cats") == {"购物": 200.0})
check("纯收入日 cats 为空对象", bd.get("10", {}).get("cats") == {})
check("cats 合计=当日支出", all(abs(sum(x["cats"].values()) - x["total"]) < 0.005 for x in r["byDay"]))
check("cats 不含收入分类", "工资" not in json.dumps([x["cats"] for x in r["byDay"]], ensure_ascii=False))

# —— 重新结算刷新构成 ——
add(c1, 60, PREV + "-15", {"payMethod": "现金"})
s, _, b = req("POST", "/api/settlements/" + PREV + "/refresh", cookie=c1)
r2 = jbody(b)
bd2 = {x["day"]: x for x in r2["byDay"]}
check("重新结算后 15 日餐饮 110", bd2["15"]["cats"].get("餐饮") == 110.0, str(bd2["15"]))
check("月报 CSV 仍正常", req("GET", "/api/settlements/" + PREV + "/export", cookie=c1)[0] == 200)

# —— 旧快照兼容：手工剥离 cats ——
dbp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "ledger.db")
conn = sqlite3.connect(dbp)
uid = conn.execute("SELECT id FROM users WHERE username=?", (U1,)).fetchone()[0]
old = json.loads(conn.execute("SELECT report FROM settlements WHERE user_id=? AND month=?",
                              (uid, PREV)).fetchone()[0])
old["byDay"] = [{k: v for k, v in x.items() if k != "cats"} for x in old["byDay"]]
conn.execute("UPDATE settlements SET report=? WHERE user_id=? AND month=?",
             (json.dumps(old, ensure_ascii=False), uid, PREV))
conn.commit()
conn.close()
s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c1)
check("旧快照可读（无 cats）", s == 200 and "cats" not in jbody(b)["byDay"][0])
s, _, b = req("POST", "/api/settlements/" + PREV + "/refresh", cookie=c1)
check("重新结算恢复 cats", s == 200 and "cats" in jbody(b)["byDay"][0])

# —— 前端 ——
s, _, b = req("GET", "/", cookie=c1)
check("首页含环形图容器", s == 200 and b"donutBox" in b and b"donutLegend" in b)
s, _, b = req("GET", "/static/home.js")
check("home.js 环形图渲染", b"renderDonut" in b and b"stroke-dasharray" in b)
s, _, b = req("GET", "/reports", cookie=c1)
check("月报页含分类条形容器", s == 200 and b"rCatBars" in b)
s, _, b = req("GET", "/static/reports.js")
check("reports.js 堆叠柱+条形", b"stack-seg" in b and b"cat-bar-fill" in b and b"d.cats" in b)
s, _, b = req("GET", "/profile", cookie=c1)
check("个人信息页含主题选择", s == 200 and b'id="theme"' in b and "夜间模式".encode() in b)
s, _, b = req("GET", "/static/profile.js")
check("profile.js 主题应用", b"applyTheme" in b)
s, _, b = req("GET", "/static/colors.js")
check("colors.js 五主题", b'"default", "warm", "forest", "violet", "dark"' in b)
s, _, b = req("GET", "/static/style.css")
for t in ("warm", "forest", "violet", "dark"):
    check("CSS 主题块 " + t, ('data-theme="%s"' % t).encode() in b)
check("CSS 环形图/堆叠/条形样式", b".donut-wrap" in b and b".stack-seg" in b and b".cat-bar-track" in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)