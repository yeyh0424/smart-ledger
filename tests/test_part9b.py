# -*- coding: utf-8 -*-
"""第九轮②回归：趋势洞察 /api/trends + /trends 页（实时聚合/储蓄率/分类对比/窗口校验）。
须对测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
"""
import json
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

PASSED = []
FAILED = []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def req(method, path, body=None, cookie=None, raw=None, follow=True):
    r = urllib.request.Request(BASE + quote(path, safe="/?&=%"), method=method)
    r.add_header("Content-Type", "application/json")
    if cookie:
        r.add_header("Cookie", cookie)
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    opener = urllib.request.urlopen if follow else urllib.request.build_opener(NoRedirect).open
    try:
        resp = opener(r, data, timeout=30)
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


def months_ago(n):
    y, m = NOW.year, NOW.month
    for _ in range(n):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return "%04d-%02d" % (y, m)


def add(cookie, amount, month, extra=None):
    body = {"amount": amount, "category": "餐饮", "payMethod": "微信",
            "spentAt": month + "-05T12:00", "note": "t"}
    if extra:
        body.update(extra)
    s, _, b = req("POST", "/api/entries", body, cookie=cookie)
    return s, jbody(b).get("entry", {})


def trends(cookie, q=""):
    s, _, b = req("GET", "/api/trends" + q, cookie=cookie)
    return s, jbody(b)


M0, M1, M2, M13 = CUR, months_ago(1), months_ago(2), months_ago(13)
suffix = str(int(time.time()))[-6:]
U1, U2 = "t_xc" + suffix, "t_xd" + suffix
P = "pass1234abcd"

s, h, b = req("POST", "/api/auth/register", {"username": U1, "password": P})
c1 = sc(h)
check("注册 U1", s == 200 and bool(c1))
time.sleep(10.5)
s, h, b = req("POST", "/api/auth/register", {"username": U2, "password": P})
c2 = sc(h)
check("注册 U2", s == 200 and bool(c2))

# —— 铺底：三个月支出 + 两个月收入 + 窗口外一笔 ——
_, e0 = add(c1, 100, M0)
_, i0 = add(c1, 300, M0, {"kind": "income", "category": "工资"})
_, e1 = add(c1, 50, M1, {"category": "交通"})
_, i1 = add(c1, 100, M1, {"kind": "income", "category": "工资"})
_, e2 = add(c1, 200, M2)
_, e13 = add(c1, 999, M13)
check("铺底 6 笔", all(e.get("id") for e in (e0, i0, e1, i1, e2, e13)))

# —— 鉴权与参数校验 ——
check("未登入 401", req("GET", "/api/trends")[0] == 401)
check("months=0 400", trends(c1, "?months=0")[0] == 400)
check("months=25 400", trends(c1, "?months=25")[0] == 400)
check("months=abc 400", trends(c1, "?months=abc")[0] == 400)
check("months=-3 400", trends(c1, "?months=-3")[0] == 400)
check("5 个分类 400", trends(c1, "?cats=餐饮,交通,购物,居住,娱乐")[0] == 400)
check("超长分类名 400", trends(c1, "?cats=一二三四五六七八九十甲乙丙")[0] == 400)

# —— 默认 12 个月窗口 ——
s, d = trends(c1)
check("默认 200", s == 200)
check("series 12 个月升序", len(d.get("series", [])) == 12
      and d["series"][0]["month"] == months_ago(11) and d["series"][-1]["month"] == CUR)
check("range 标注", d.get("range") == {"from": months_ago(11), "to": CUR})
check("currency 透出", d.get("currency") == "CNY")
by_m = {x["month"]: x for x in d.get("series", [])}
check("本月 100/300/结余200", by_m.get(M0) == {"month": M0, "expense": 100, "income": 300, "balance": 200})
check("上月 50/100/结余50", by_m.get(M1) == {"month": M1, "expense": 50, "income": 100, "balance": 50})
check("两月前 200/0/结余-200", by_m.get(M2) == {"month": M2, "expense": 200, "income": 0, "balance": -200})
check("无账月补零", by_m.get(months_ago(5)) == {"month": months_ago(5), "expense": 0, "income": 0, "balance": 0})
check("13 个月前不在窗口", M13 not in by_m)

sm = d.get("summary", {})
check("总支出 350", sm.get("totalExpense") == 350)
check("总收入 400", sm.get("totalIncome") == 400)
check("总结余 50", sm.get("balance") == 50)
check("有数据月份 3", sm.get("activeMonths") == 3)
check("月均支出 116.67", sm.get("avgExpense") == 116.67)
check("储蓄率 12.5%", sm.get("savingsRate") == 12.5)
check("最高消费月", sm.get("maxMonth") == {"month": M2, "expense": 200})
check("最低消费月", sm.get("minMonth") == {"month": M1, "expense": 50})
check("默认无分类对比", d.get("categories") == [])

# —— 窗口伸缩 ——
s, d = trends(c1, "?months=6")
check("6 个月窗口", s == 200 and len(d["series"]) == 6 and d["summary"]["totalExpense"] == 350)
s, d = trends(c1, "?months=24")
check("24 个月窗口含 13 月前", s == 200 and len(d["series"]) == 24
      and d["summary"]["totalExpense"] == 1349)
s, d = trends(c1, "?months=1")
check("1 个月窗口只含本月", s == 200 and len(d["series"]) == 1
      and d["summary"]["totalExpense"] == 100 and d["summary"]["savingsRate"] == round(200 / 300 * 100, 1))

# —— 分类对比 ——
s, d = trends(c1, "?cats=餐饮,交通")
check("分类对比 200", s == 200 and len(d.get("categories", [])) == 2)
cats = {c["category"]: c for c in d.get("categories", [])}
check("餐饮序列补零且正确", len(cats.get("餐饮", {}).get("points", [])) == 12
      and {p["month"]: p["total"] for p in cats["餐饮"]["points"]}[M0] == 100
      and {p["month"]: p["total"] for p in cats["餐饮"]["points"]}[M2] == 200
      and {p["month"]: p["total"] for p in cats["餐饮"]["points"]}[M1] == 0)
check("交通序列正确", {p["month"]: p["total"] for p in cats["交通"]["points"]}[M1] == 50)
check("收入分类不计入对比", {p["month"]: p["total"] for p in cats["餐饮"]["points"]}[months_ago(3)] == 0)
s, d = trends(c1, "?cats=餐饮,餐饮,交通")
check("重复分类去重", s == 200 and len(d["categories"]) == 2)
s, d = trends(c1, "?cats=,,,,")
check("空分类串忽略", s == 200 and d["categories"] == [])
s, d = trends(c1, "?cats=不存在的分类")
check("未使用分类全零", s == 200 and all(p["total"] == 0 for p in d["categories"][0]["points"]))

# —— 空账号口径 ——
s, d = trends(c2)
check("空账号 200 全零", s == 200 and d["summary"]["totalExpense"] == 0
      and d["summary"]["activeMonths"] == 0 and d["summary"]["avgExpense"] == 0)
check("无收入储蓄率 None", d["summary"]["savingsRate"] is None)
check("无支出最高/最低月 None", d["summary"]["maxMonth"] is None and d["summary"]["minMonth"] is None)
_, u2i = add(c2, 500, M0, {"kind": "income", "category": "工资"})
s, d = trends(c2)
check("纯收入储蓄率 100%", d["summary"]["savingsRate"] == 100 and d["summary"]["maxMonth"] is None)

# —— 软删实时回落（第九轮③联动，不改结算快照口径） ——
req("DELETE", "/api/entries/%d" % e0["id"], cookie=c1)
s, d = trends(c1)
check("删除后趋势实时回落", d["summary"]["totalExpense"] == 250)
req("POST", "/api/trash/%d/restore" % e0["id"], cookie=c1)
s, d = trends(c1)
check("恢复后趋势实时回升", d["summary"]["totalExpense"] == 350)

# —— 页面与资产 ——
s, _, b = req("GET", "/trends", cookie=c1)
check("趋势页 200", s == 200 and b"trendChart" in b and b"catPick" in b and b"trendSummary" in b)
check("趋势页未登入跳转", req("GET", "/trends", follow=False)[0] in (302, 303))
s, _, b = req("GET", "/static/trends.js")
check("trends.js 关键逻辑", b"/api/trends" in b and b"polyline" in b and b"savingsRate" in b
      and b"renderCats" in b and b"LedgerColors.catColor" in b)
s, _, b = req("GET", "/static/style.css")
check("CSS 含第九轮②样式", b".trend-summary" in b and b".trend-svg" in b and b".cat-pick" in b)
s, _, b = req("GET", "/", cookie=c1)
check("首页含趋势 tile 与导航", s == 200 and "/trends".encode() in b and "趋势洞察".encode() in b)
for page in ("/ledger", "/reports", "/recurring", "/profile"):
    s, _, b = req("GET", page, cookie=c1)
    check("导航互连 " + page, s == 200 and b'href="/trends"' in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)