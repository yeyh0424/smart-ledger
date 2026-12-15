# -*- coding: utf-8 -*-
"""第七轮第二部分回归：流水页高级筛选（关键词/日期区间/金额区间/类型/标签/报销）+ 按日小计 + CSV 导出。
须对测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
"""
import csv
import io
import json
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from urllib.parse import quote, urlencode

BASE = "http://127.0.0.1:8899"
BJT = timezone(timedelta(hours=8))
NOW = datetime.now(BJT)
CUR = NOW.strftime("%Y-%m")
D01, D02, D03 = CUR + "-01", CUR + "-02", CUR + "-03"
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


def flow(cookie, params):
    s, _, b = req("GET", "/api/entries?" + urlencode(params), cookie=cookie)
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

# —— 铺底数据：3 天 6 笔 ——
add(c1, 20, D01, {"merchant": "全家便利店", "tags": ["出差"], "reimburse": "pending", "note": "早餐"})
add(c1, 80, D01, {"category": "交通", "payMethod": "支付宝", "merchant": "滴滴出行"})
add(c1, 5000, D02, {"kind": "income", "category": "工资", "payMethod": "银行卡", "merchant": "公司"})
add(c1, 45.5, D02, {"merchant": "楼下食堂", "tags": ["午餐", "出差"], "note": "工作餐"})
add(c1, 300, D03, {"category": "购物", "payMethod": "信用卡", "merchant": "京东商城", "reimburse": "done"})
add(c1, 12, D03, {"note": "饮料"})

# —— 按日小计 ——
s, d = flow(c1, {"month": CUR, "daily": 1, "pageSize": 50})
check("流水查询 200", s == 200 and d.get("total") == 6)
check("range 标注月份", d.get("range") == CUR)
dt = {x["date"]: x for x in d.get("dayTotals", [])}
check("三天小计齐全", set(dt) == {D01, D02, D03}, str(set(dt)))
check("D01 支出 100/2 笔", dt.get(D01, {}).get("expense") == 100.0 and dt[D01]["count"] == 2)
check("D02 支出 45.5+收入 5000", dt.get(D02, {}).get("expense") == 45.5 and dt[D02]["income"] == 5000.0)
check("D03 支出 312/2 笔", dt.get(D03, {}).get("expense") == 312.0 and dt[D03]["count"] == 2)
check("合计支出 457.5/收入 5000", d.get("sum") == 457.5 and d.get("incomeSum") == 5000.0)
s, d = flow(c1, {"month": CUR, "pageSize": 50})
check("不带 daily 无 dayTotals", "dayTotals" not in d)

# —— 单项筛选 ——
s, d = flow(c1, {"month": CUR, "kind": "income"})
check("类型筛选 income 1 笔", d.get("total") == 1 and d["entries"][0]["kind"] == "income")
s, d = flow(c1, {"month": CUR, "kind": "expense"})
check("类型筛选 expense 5 笔", d.get("total") == 5 and d.get("sum") == 457.5)
s, d = flow(c1, {"month": CUR, "q": "全家"})
check("关键词命中商家", d.get("total") == 1 and d["entries"][0]["merchant"] == "全家便利店")
s, d = flow(c1, {"month": CUR, "q": "工作餐"})
check("关键词命中备注", d.get("total") == 1 and d["entries"][0]["amount"] == 45.5)
s, d = flow(c1, {"month": CUR, "q": "交通"})
check("关键词命中分类", d.get("total") == 1 and d["entries"][0]["category"] == "交通")
s, d = flow(c1, {"month": CUR, "q": "午餐"})
check("关键词命中标签", d.get("total") == 1 and d["entries"][0]["amount"] == 45.5)
s, d = flow(c1, {"month": CUR, "tag": "出差"})
check("标签精确筛选 2 笔", d.get("total") == 2, str(d.get("total")))
s, d = flow(c1, {"month": CUR, "tag": "出"})
check("标签非全词不命中", d.get("total") == 0)
s, d = flow(c1, {"month": CUR, "reimburse": "pending"})
check("报销筛选 pending 1 笔", d.get("total") == 1 and d["entries"][0]["reimburse"] == "pending")
s, d = flow(c1, {"month": CUR, "reimburse": "done"})
check("报销筛选 done 1 笔", d.get("total") == 1 and d["entries"][0]["amount"] == 300.0)
s, d = flow(c1, {"month": CUR, "minAmount": 50, "maxAmount": 400})
check("金额区间 2 笔", d.get("total") == 2 and d.get("sum") == 380.0, str(d.get("total")))
s, d = flow(c1, {"month": CUR, "minAmount": 1000})
check("金额下限命中收入", d.get("total") == 1 and d.get("incomeSum") == 5000.0)
s, d = flow(c1, {"dateFrom": D01, "dateTo": D02, "daily": 1, "pageSize": 50})
check("日期区间 4 笔", d.get("total") == 4 and d.get("range") == D01 + "~" + D02)
check("区间小计只含两天", {x["date"] for x in d.get("dayTotals", [])} == {D01, D02})
s, d = flow(c1, {"dateFrom": D02, "dateTo": D02})
check("单日区间 2 笔", d.get("total") == 2)

# —— 组合筛选 ——
s, d = flow(c1, {"month": CUR, "kind": "expense", "tag": "出差", "minAmount": 30})
check("类型+标签+金额组合 1 笔", d.get("total") == 1 and d["entries"][0]["amount"] == 45.5)
s, d = flow(c1, {"dateFrom": D01, "dateTo": D03, "q": "京东", "reimburse": "done"})
check("区间+关键词+报销组合 1 笔", d.get("total") == 1 and d["entries"][0]["merchant"] == "京东商城")
s, d = flow(c1, {"month": CUR, "kind": "expense", "pageSize": 2, "page": 2})
check("筛选后分页 total=5", d.get("total") == 5 and len(d.get("entries", [])) == 2 and d.get("page") == 2)
check("筛选后 sum 为全量 457.5", d.get("sum") == 457.5)

# —— 校验 ——
for name, params in [
    ("日期缺一 400", {"dateFrom": D01}),
    ("日期格式坏 400", {"dateFrom": "2026/12/01", "dateTo": D02}),
    ("日期不存在 400", {"dateFrom": "2026-02-30", "dateTo": "2026-03-01"}),
    ("起晚于止 400", {"dateFrom": D03, "dateTo": D01}),
    ("区间超一年 400", {"dateFrom": "2024-01-01", "dateTo": "2026-01-01"}),
    ("金额非数 400", {"month": CUR, "minAmount": "abc"}),
    ("金额负数 400", {"month": CUR, "maxAmount": -1}),
    ("小大于大 400", {"month": CUR, "minAmount": 100, "maxAmount": 50}),
    ("坏类型 400", {"month": CUR, "kind": "bad"}),
    ("坏报销 400", {"month": CUR, "reimburse": "bad"}),
    ("坏方式 400", {"month": CUR, "method": "bad"}),
    ("超长关键词 400", {"month": CUR, "q": "x" * 41}),
    ("超长标签 400", {"month": CUR, "tag": "x" * 13}),
]:
    s, _ = flow(c1, params)
    check(name, s == 400, "got %d" % s)

# —— CSV 导出 ——
s, h, b = req("GET", "/api/entries/export?month=" + CUR, cookie=c1)
check("导出 200", s == 200)
check("Content-Type text/csv", "text/csv" in h.get("Content-Type", ""))
check("attachment 文件名", "attachment" in h.get("Content-Disposition", "") and ("ledger-%s.csv" % CUR) in h.get("Content-Disposition", ""))
check("UTF-8 BOM", b.startswith(b"\xef\xbb\xbf"))
rows = list(csv.reader(io.StringIO(b.decode("utf-8-sig"))))
check("表头 13 列含时间/类型/标签", len(rows[0]) == 13 and rows[0][0] == "时间" and rows[0][1] == "类型" and "标签" in rows[0])
check("导出 6 行数据", len(rows) == 7, str(len(rows)))
check("中文商家完好", any("全家便利店" in r for r in rows[1:]))
check("收入行译名", any(r[1] == "收入" and r[3] == "工资" for r in rows[1:]))
check("标签顿号连接", any("午餐、出差" in r or "出差、午餐" in r for r in rows[1:]))
check("报销译名", any("待报销" in r for r in rows[1:]))
s, h, b = req("GET", "/api/entries/export?month=" + CUR + "&kind=income", cookie=c1)
rows = list(csv.reader(io.StringIO(b.decode("utf-8-sig"))))
check("筛选导出仅收入 1 行", len(rows) == 2 and rows[1][1] == "收入")
s, h, b = req("GET", "/api/entries/export?dateFrom=" + D01 + "&dateTo=" + D02, cookie=c1)
rows = list(csv.reader(io.StringIO(b.decode("utf-8-sig"))))
check("区间导出 4 行", len(rows) == 5)
check("区间导出文件名", ("ledger-%s_%s.csv" % (D01, D02)) in h.get("Content-Disposition", ""))
s, _, b = req("GET", "/api/entries/export?month=" + CUR + "&minAmount=abc", cookie=c1)
check("导出坏参数 400", s == 400)
s, _, b = req("GET", "/api/entries/export?month=" + CUR)
check("未登入导出 401", s == 401)
s, h, b = req("GET", "/api/entries/export?month=" + CUR, cookie=c2)
rows = list(csv.reader(io.StringIO(b.decode("utf-8-sig"))))
check("U2 导出仅表头（隔离）", len(rows) == 1)

# —— 页面 ——
s, h, b = req("GET", "/ledger")
check("未登入 /ledger 302", s == 302 or (s == 200 and b"auth" in b))
# urllib 会跟随 302 到 /，未登入 / 返回登入页
check("未登入落到登入页", b"\xe7\x99\xbb\xe5\x85\xa5" in b or "登入".encode() in b)
s, _, b = req("GET", "/ledger", cookie=c1)
check("登入 /ledger 200", s == 200 and "账单流水".encode() in b)
s, _, b = req("GET", "/static/ledger.js")
check("ledger.js 200", s == 200 and b"dayTotals" in b)
s, d = flow(c2, {"month": CUR, "daily": 1})
check("U2 流水为空（隔离）", d.get("total") == 0 and d.get("dayTotals") == [])

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)