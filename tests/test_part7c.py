# -*- coding: utf-8 -*-
"""第七轮第三部分回归：月报深化（收支结余三栏/每日收支明细/分类×方式交叉表/商家TOP/标签统计/月报CSV）+ 旧快照兼容。
须对测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
"""
import csv
import io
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
NOW = datetime.now(BJT)
CUR = NOW.strftime("%Y-%m")


def shift(month, n):
    y, m = int(month[:4]), int(month[5:7])
    t = y * 12 + m - 1 + n
    return "%04d-%02d" % (t // 12, t % 12 + 1)


PREV = shift(CUR, -1)
PREV2 = shift(CUR, -2)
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
    s, _, b = req("POST", "/api/entries", body, cookie=cookie)
    return s, jbody(b)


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

# —— 上月铺底：3 天 4 笔（含收入/商家/标签） ——
add(c1, 5000, PREV + "-10", {"kind": "income", "category": "工资", "payMethod": "银行卡", "merchant": "公司"})
add(c1, 50, PREV + "-15", {"merchant": "商家A", "tags": ["出差"]})
add(c1, 30, PREV + "-15", {"payMethod": "支付宝", "merchant": "商家A", "tags": ["出差", "午餐"]})
add(c1, 200, PREV + "-20", {"category": "购物", "payMethod": "信用卡", "merchant": "商家B", "tags": ["大件"]})

s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c1)
r = jbody(b)
check("上月报告 200", s == 200)
check("支出 280/收入 5000/结余 4720", r.get("total") == 280.0 and r.get("incomeTotal") == 5000.0 and r.get("balance") == 4720.0)
check("支出笔数 3", r.get("count") == 3)

# —— 每日收支明细 ——
bd = {x["day"]: x for x in r.get("byDay", [])}
check("按日含收入日共 3 天", set(bd) == {"10", "15", "20"}, str(set(bd)))
check("10 日收入 5000/支出 0", bd.get("10", {}).get("income") == 5000.0 and bd["10"]["total"] == 0.0)
check("15 日支出 80/2 笔", bd.get("15", {}).get("total") == 80.0 and bd["15"]["count"] == 2)
check("20 日支出 200", bd.get("20", {}).get("total") == 200.0)

# —— 分类 × 支付方式交叉表 ——
ct = r.get("crossTable", {})
check("交叉表列序按方式总额降序", ct.get("methods") == ["信用卡", "微信", "支付宝"], str(ct.get("methods")))
rows = {x["category"]: x for x in ct.get("rows", [])}
check("餐饮行 微信50+支付宝30", rows.get("餐饮", {}).get("byMethod") == {"微信": 50.0, "支付宝": 30.0} and rows["餐饮"]["total"] == 80.0)
check("购物行 信用卡200", rows.get("购物", {}).get("byMethod") == {"信用卡": 200.0})
check("交叉表不含收入分类", "工资" not in rows)

# —— 商家 TOP / 标签统计 ——
tm = r.get("topMerchants", [])
check("商家TOP 商家B 200 居首", len(tm) == 2 and tm[0]["merchant"] == "商家B" and tm[0]["total"] == 200.0)
check("商家A 合并 80/2 笔", tm[1]["merchant"] == "商家A" and tm[1]["total"] == 80.0 and tm[1]["count"] == 2)
check("收入商家不计入", all(x["merchant"] != "公司" for x in tm))
bt = {x["tag"]: x for x in r.get("byTag", [])}
check("标签统计 3 个", set(bt) == {"出差", "午餐", "大件"}, str(set(bt)))
check("出差 80/2 笔（多标签分别计）", bt.get("出差", {}).get("total") == 80.0 and bt["出差"]["count"] == 2)
check("标签榜首大件 200", r["byTag"][0]["tag"] == "大件" and r["byTag"][0]["total"] == 200.0)

# —— 重新结算刷新交叉表 ——
add(c1, 60, PREV + "-15", {"payMethod": "现金", "merchant": "商家A"})
s, _, b = req("POST", "/api/settlements/" + PREV + "/refresh", cookie=c1)
r2 = jbody(b)
check("重新结算 200 支出 340", s == 200 and r2.get("total") == 340.0)
rows2 = {x["category"]: x for x in r2["crossTable"]["rows"]}
check("现金列新增", "现金" in r2["crossTable"]["methods"] and rows2["餐饮"]["byMethod"].get("现金") == 60.0)
check("商家A 累计 140/3 笔", r2["topMerchants"][-1]["merchant"] == "商家A" and r2["topMerchants"][-1]["total"] == 140.0)

# —— 月报 CSV 导出 ——
s, h, b = req("GET", "/api/settlements/" + PREV + "/export", cookie=c1)
check("导出 200", s == 200)
check("text/csv + attachment", "text/csv" in h.get("Content-Type", "") and ("ledger-report-%s.csv" % PREV) in h.get("Content-Disposition", ""))
check("UTF-8 BOM", b.startswith(b"\xef\xbb\xbf"))
text = b.decode("utf-8-sig")
rows = list(csv.reader(io.StringIO(text)))
flat = ["|".join(x) for x in rows]
check("总览三行", ("支出合计|340.00" in flat) and ("收入合计|5000.00" in flat) and ("结余|4660.00" in flat), str(flat[:12]))
for sec in ["分类支出", "支付方式", "分类×支付方式交叉表（支出）", "商家 TOP", "标签统计（支出，一笔多标签分别计入）", "每日明细", "大额支出 TOP5"]:
    check("含段落 " + sec, sec in text)
cross_head = next(x for x in rows if x and x[0] == "分类" and "合计" in x)
check("交叉表表头含现金列", "现金" in cross_head)
day10 = next(x for x in rows if x and x[0] == PREV + "-10")
check("每日明细 10 日收入 5000", day10[1] == "0.00" and day10[2] == "5000.00" and day10[3] == "1")
check("商家TOP行 商家B 200", any(x and x[0] == "商家B" and x[1] == "200.00" for x in rows))
s, _, b = req("GET", "/api/settlements/" + CUR + "/export", cookie=c1)
check("当月导出 400", s == 400)
s, _, b = req("GET", "/api/settlements/" + PREV2 + "/export", cookie=c1)
check("无账目月导出 404", s == 404)
s, _, b = req("GET", "/api/settlements/" + PREV + "/export")
check("未登入导出 401", s == 401)
s, _, b = req("GET", "/api/settlements/" + PREV + "/export", cookie=c2)
check("U2 导出他人月份 404（隔离）", s == 404)

# —— 旧快照兼容：手工把 PREV2 快照回写为旧格式 ——
add(c1, 90, PREV2 + "-05", {"merchant": "老店"})
s, _, b = req("GET", "/api/settlements/" + PREV2, cookie=c1)
old = jbody(b)
for k in ("incomeTotal", "balance", "crossTable", "topMerchants", "byTag"):
    old.pop(k, None)
old["byDay"] = [{"day": x["day"], "total": x["total"]} for x in old["byDay"]]
dbp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "ledger.db")
conn = sqlite3.connect(dbp)
uid = conn.execute("SELECT id FROM users WHERE username=?", (U1,)).fetchone()[0]
conn.execute("UPDATE settlements SET report=? WHERE user_id=? AND month=?",
             (json.dumps(old, ensure_ascii=False), uid, PREV2))
conn.commit()
conn.close()
s, _, b = req("GET", "/api/settlements/" + PREV2, cookie=c1)
check("旧快照可读", s == 200 and "crossTable" not in jbody(b))
s, h, b = req("GET", "/api/settlements/" + PREV2 + "/export", cookie=c1)
text2 = b.decode("utf-8-sig")
check("旧快照导出 200", s == 200)
check("旧快照无交叉表/商家TOP段", "交叉表" not in text2 and "商家 TOP" not in text2)
check("旧快照仍有每日明细", "每日明细" in text2 and (PREV2 + "-05") in text2)
s, _, b = req("POST", "/api/settlements/" + PREV2 + "/refresh", cookie=c1)
check("重新结算升级为新格式", s == 200 and "crossTable" in jbody(b) and jbody(b).get("topMerchants"))

# —— 页面 ——
s, _, b = req("GET", "/reports", cookie=c1)
check("月报页含新段落", s == 200 and b"rCrossSec" in b and b"r3col" in b and b"exportReportBtn" in b)
s, _, b = req("GET", "/static/reports.js")
check("reports.js 新版", s == 200 and b"topMerchants" in b and b"crossTable" in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)