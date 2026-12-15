# -*- coding: utf-8 -*-
"""第二部分回归：记账 CRUD / 筛选分页 / 月统计 / 用户隔离。
直连 127.0.0.1:8799。不触发爆破锁定；跑完请执行 cleanup_test_users.py。
"""
import json
import sys
import time
import urllib.request
import urllib.error
from urllib.parse import quote

BASE = "http://127.0.0.1:8799"
PASSED = []
FAILED = []


def req(method, path, body=None, cookie=None):
    r = urllib.request.Request(BASE + quote(path, safe="/?&=%"), method=method)
    r.add_header("Content-Type", "application/json")
    if cookie:
        r.add_header("Cookie", cookie)
    data = json.dumps(body).encode() if body is not None else None
    try:
        resp = urllib.request.urlopen(r, data, timeout=15)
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
for m, p in (("GET", "/api/entries"), ("GET", "/api/stats"), ("GET", "/api/meta"),
             ("POST", "/api/entries"), ("PUT", "/api/entries/1"), ("DELETE", "/api/entries/1")):
    s, _, b = req(m, p, {} if m in ("POST", "PUT") else None)
    check("未登入 %s %s 401" % (m, p), s == 401)

E = {"amount": 50.55, "category": "餐饮", "payMethod": "微信",
     "spentAt": "2026-12-10T12:30", "note": "午饭"}

# 校验
for name, bad in (
    ("金额 0", dict(E, amount=0)),
    ("金额负数", dict(E, amount=-5)),
    ("金额非数字", dict(E, amount="abc")),
    ("金额过大", dict(E, amount=1e10)),
    ("坏方式", dict(E, payMethod="比特币")),
    ("坏时间", dict(E, spentAt="not-a-date")),
    ("空分类", dict(E, category="")),
    ("长备注", dict(E, note="x" * 201)),
):
    s, _, b = req("POST", "/api/entries", bad, cookie=c1)
    check("校验 " + name + " 400", s == 400)

# 正常创建（含时间归一化）
s, _, b = req("POST", "/api/entries", E, cookie=c1)
d = jbody(b)
e1 = d.get("entry", {}).get("id")
check("创建账目 200", s == 200 and e1 is not None)
check("时间归一化 BJT", d.get("entry", {}).get("spentAt") == "2026-12-10T12:30:00+08:00",
      str(d.get("entry", {}).get("spentAt")))
check("金额两位小数", d.get("entry", {}).get("amount") == 50.55)
check("来源 manual", d.get("entry", {}).get("source") == "manual")

s, _, b = req("POST", "/api/entries", dict(E, amount=20, category="交通", payMethod="支付宝", note=""), cookie=c1)
e2 = jbody(b).get("entry", {}).get("id")
s, _, b = req("POST", "/api/entries", dict(E, amount=100, payMethod="现金"), cookie=c1)
e3 = jbody(b).get("entry", {}).get("id")
s, _, b = req("POST", "/api/entries", dict(E, amount=300, category="购物", payMethod="银行卡",
                                          spentAt="2026-11-05T09:00"), cookie=c1)
e4 = jbody(b).get("entry", {}).get("id")
check("再建 3 笔", all(x is not None for x in (e2, e3, e4)))

# 列表与月份过滤
s, _, b = req("GET", "/api/entries?month=2026-12", cookie=c1)
d = jbody(b)
check("12月 3 笔合计 170.55", d.get("total") == 3 and d.get("sum") == 170.55, str(d))
s, _, b = req("GET", "/api/entries?month=2026-11", cookie=c1)
d = jbody(b)
check("11月 1 笔合计 300", d.get("total") == 1 and d.get("sum") == 300)
s, _, b = req("GET", "/api/entries?month=2026-12&category=" + quote("餐饮"), cookie=c1)
d = jbody(b)
check("分类筛选 2 笔 150.55", d.get("total") == 2 and d.get("sum") == 150.55)
s, _, b = req("GET", "/api/entries?month=2026-12&method=微信", cookie=c1)
d = jbody(b)
check("方式筛选 1 笔", d.get("total") == 1 and d.get("sum") == 50.55)
s, _, b = req("GET", "/api/entries?month=2026-12&pageSize=2&page=1", cookie=c1)
d1 = jbody(b)
s, _, b = req("GET", "/api/entries?month=2026-12&pageSize=2&page=2", cookie=c1)
d2 = jbody(b)
check("分页 2+1", len(d1.get("entries", [])) == 2 and len(d2.get("entries", [])) == 1
      and d1.get("total") == 3)
s, _, b = req("GET", "/api/entries?month=2026-13", cookie=c1)
check("坏月份 400", s == 400)
s, _, b = req("GET", "/api/entries?month=2026-12&method=比特币", cookie=c1)
check("坏方式筛选 400", s == 400)

# 编辑（改自定义分类）
s, _, b = req("PUT", "/api/entries/%d" % e1, dict(E, amount=60, category="美食"), cookie=c1)
d = jbody(b)
check("编辑 200", s == 200 and d.get("entry", {}).get("amount") == 60
      and d.get("entry", {}).get("category") == "美食")
s, _, b = req("GET", "/api/meta", cookie=c1)
check("meta 含自定义分类", "美食" in jbody(b).get("categories", [])
      and "餐饮" in jbody(b).get("categories", []))

# 月统计 + 上限百分比
s, _, b = req("POST", "/api/profile", {"nickname": "统计员", "currency": "CNY", "monthlyLimit": 200}, cookie=c1)
check("设上限 200", s == 200)
s, _, b = req("GET", "/api/stats?month=2026-12", cookie=c1)
d = jbody(b)
check("统计总额 180", d.get("total") == 180 and d.get("count") == 3, str(d))
check("上限百分比 90", d.get("percent") == 90.0)
cats = {c["category"]: c["total"] for c in d.get("byCategory", [])}
check("分类统计", cats == {"美食": 60, "餐饮": 100, "交通": 20}, str(cats))
pays = {m["method"]: m["total"] for m in d.get("byMethod", [])}
check("方式统计", pays == {"微信": 60, "支付宝": 20, "现金": 100}, str(pays))
s, _, b = req("GET", "/api/stats?month=2026-11", cookie=c1)
d = jbody(b)
check("11月统计 300/150%", d.get("total") == 300 and d.get("percent") == 150.0)

# 用户隔离
s, _, b = req("GET", "/api/entries?month=2026-12", cookie=c2)
check("U2 列表为空", jbody(b).get("total") == 0)
s, _, b = req("PUT", "/api/entries/%d" % e1, E, cookie=c2)
check("U2 改 U1 账目 404", s == 404)
s, _, b = req("DELETE", "/api/entries/%d" % e1, cookie=c2)
check("U2 删 U1 账目 404", s == 404)
s, _, b = req("GET", "/api/stats?month=2026-12", cookie=c2)
check("U2 统计为 0", jbody(b).get("total") == 0)

# 删除
s, _, b = req("DELETE", "/api/entries/%d" % e3, cookie=c1)
check("删除 200", s == 200)
s, _, b = req("DELETE", "/api/entries/%d" % e3, cookie=c1)
check("重复删除 404", s == 404)
s, _, b = req("GET", "/api/entries?month=2026-12", cookie=c1)
d = jbody(b)
check("删后 2 笔 80", d.get("total") == 2 and d.get("sum") == 80)

# 不存在的 id
s, _, b = req("PUT", "/api/entries/99999999", E, cookie=c1)
check("改不存在 404", s == 404)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)