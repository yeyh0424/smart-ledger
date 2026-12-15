# -*- coding: utf-8 -*-
"""第七轮第一部分回归：账目字段扩展（kind/merchant/tags/reimburse/票据关联）+ 收支分离统计。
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
PREV = ("%04d-%02d" % (NOW.year - 1, 12)) if NOW.month == 1 else ("%04d-%02d" % (NOW.year, NOW.month - 1))
PASSED = []
FAILED = []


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


def add(cookie, amount, extra=None, day="01"):
    body = {"amount": amount, "category": "餐饮", "payMethod": "微信",
            "spentAt": CUR + "-" + day + "T12:00", "note": "t"}
    if extra:
        body.update(extra)
    s, _, b = req("POST", "/api/entries", body, cookie=cookie)
    return s, jbody(b)


def stats(cookie, month=None):
    s, _, b = req("GET", "/api/stats?month=" + (month or CUR), cookie=cookie)
    return s, jbody(b)


def multipart(files):
    b = "----ledgerTestBoundaryP7a"
    body = b""
    for fname, ctype, content in files:
        body += ('--%s\r\nContent-Disposition: form-data; name="files"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                 % (b, fname, ctype)).encode("utf-8")
        body += content + b"\r\n"
    body += ("--%s--\r\n" % b).encode()
    return body, "multipart/form-data; boundary=" + b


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

# —— 默认值向后兼容 ——
s, d = add(c1, 30)
e1 = d.get("entry", {})
check("旧式记账 200", s == 200)
check("默认 kind=expense", e1.get("kind") == "expense")
check("默认 merchant/tags/reimburse", e1.get("merchant") == "" and e1.get("tags") == [] and e1.get("reimburse") == "none")
check("默认无票据关联", e1.get("uploadId") is None)
check("updatedAt 已记录", bool(e1.get("updatedAt")))

# —— 新字段完整入账 ——
s, d = add(c1, 55, {"merchant": "全家便利店", "tags": ["出差", "可报销", "出差"], "reimburse": "pending"})
e2 = d.get("entry", {})
check("带新字段记账 200", s == 200)
check("merchant 保存", e2.get("merchant") == "全家便利店")
check("tags 去重", e2.get("tags") == ["出差", "可报销"], str(e2.get("tags")))
check("reimburse=pending", e2.get("reimburse") == "pending")

# —— 校验 ——
s, _ = add(c1, 1, {"kind": "bad"})
check("非法 kind 400", s == 400)
s, _ = add(c1, 1, {"merchant": "x" * 41})
check("商家超 40 字 400", s == 400)
s, _ = add(c1, 1, {"tags": "不是列表"})
check("tags 非列表 400", s == 400)
s, _ = add(c1, 1, {"tags": ["x" * 13]})
check("标签超 12 字 400", s == 400)
s, _ = add(c1, 1, {"tags": ["a", "b", "c", "d", "e", "f"]})
check("超 5 个标签 400", s == 400)
s, _ = add(c1, 1, {"reimburse": "bad"})
check("非法报销状态 400", s == 400)
s, _ = add(c1, 1, {"uploadId": 99999999})
check("关联不存在票据 400", s == 400)

# —— 收入入账与收支分离统计 ——
s, d = add(c1, 8000, {"kind": "income", "category": "工资", "merchant": "公司"})
e3 = d.get("entry", {})
check("收入入账 200", s == 200 and e3.get("kind") == "income")
s, st = stats(c1)
check("stats.total 只计支出 85", st.get("total") == 85.0, str(st.get("total")))
check("stats.incomeTotal=8000", st.get("incomeTotal") == 8000.0)
check("stats.balance=7915", st.get("balance") == 7915.0)
check("收支笔数分开", st.get("expenseCount") == 2 and st.get("incomeCount") == 2 - 1)
check("byCategory 不含工资", all(x["category"] != "工资" for x in st.get("byCategory", [])))
s, _, b = req("GET", "/api/entries?month=" + CUR + "&pageSize=50", cookie=c1)
ld = jbody(b)
check("列表 sum 只计支出", ld.get("sum") == 85.0)
check("列表 incomeSum=8000", ld.get("incomeSum") == 8000.0)

# —— 上限提醒只计支出 ——
s, _, b = req("POST", "/api/profile", {"nickname": "测试", "currency": "CNY", "monthlyLimit": 100}, cookie=c1)
check("设上限 100", s == 200)
s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=c1)
al = jbody(b).get("alerts", [])
check("85% 触发 warn（收入不计入）", len(al) == 1 and al[0]["level"] == "warn" and al[0]["percent"] == 85.0, str(al))

# —— PUT 改类型：支出→收入，提醒自动收起 ——
s, _, b = req("PUT", "/api/entries/%d" % e2["id"], {
    "amount": 55, "category": "餐饮", "payMethod": "微信",
    "spentAt": CUR + "-01T12:00", "note": "t", "kind": "income",
}, cookie=c1)
check("PUT 改为收入 200", s == 200 and jbody(b).get("entry", {}).get("kind") == "income")
s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=c1)
check("改收入后提醒收起", all(a["acked"] for a in jbody(b).get("alerts", [])))
s, st = stats(c1)
check("改后支出 30 / 收入 8055", st.get("total") == 30.0 and st.get("incomeTotal") == 8055.0)

# —— OCR 确认自动挂票据 ——
body, ct = multipart([("小票.txt", "text/plain", "午餐 12 元".encode("utf-8"))])
s, _, b = req("POST", "/api/uploads", body, cookie=c1, ctype=ct, raw=True)
upid = jbody(b).get("uploads", [{}])[0].get("id")
check("上传 200", s == 200 and upid)
did = None
for _ in range(30):
    s, _, b = req("GET", "/api/drafts?status=pending", cookie=c1)
    ds = jbody(b).get("drafts", [])
    if ds:
        did = ds[0]["id"]
        break
    time.sleep(0.3)
check("草稿生成", did is not None)
s, _, b = req("POST", "/api/drafts/%d/confirm" % did,
              {"spentAt": CUR + "-01T12:00", "merchant": "楼下食堂", "tags": ["午餐"], "reimburse": "pending"}, cookie=c1)
oe = jbody(b).get("entry", {})
check("OCR 确认 200", s == 200)
check("OCR 自动挂票据", oe.get("uploadId") == upid, str(oe.get("uploadId")))
check("OCR receipt 文件名", oe.get("receipt", {}).get("filename") == "小票.txt")
check("OCR merchant/tags/reimburse 覆盖", oe.get("merchant") == "楼下食堂" and oe.get("tags") == ["午餐"] and oe.get("reimburse") == "pending")
s, _, b = req("GET", "/api/uploads/%d/file" % upid, cookie=c1)
check("票据原文件可预览", s == 200)

# —— PUT 不传 uploadId 保留票据关联 ——
s, _, b = req("PUT", "/api/entries/%d" % oe["id"], {
    "amount": 12.34, "category": "餐饮", "payMethod": "微信",
    "spentAt": CUR + "-01T12:00", "note": "改",
}, cookie=c1)
check("PUT 保留票据关联", jbody(b).get("entry", {}).get("uploadId") == upid)

# —— 手动关联自己的票据 / 他人票据拒绝 ——
s, d = add(c1, 9, {"uploadId": upid})
check("手动挂自己的票据", s == 200 and d.get("entry", {}).get("uploadId") == upid)
s, _ = add(c2, 1, {"uploadId": upid})
check("挂他人票据 400", s == 400)

# —— 月结算收支分离（上月） ——
req("POST", "/api/entries", {"amount": 50, "category": "餐饮", "payMethod": "微信",
                             "spentAt": PREV + "-15T12:00", "note": "t"}, cookie=c1)
req("POST", "/api/entries", {"amount": 200, "category": "工资", "payMethod": "银行卡",
                             "spentAt": PREV + "-10T12:00", "note": "t", "kind": "income"}, cookie=c1)
s, _, b = req("GET", "/api/settlements/" + PREV, cookie=c1)
rep = jbody(b)
check("上月结算 200", s == 200)
check("结算 total 只计支出 50", rep.get("total") == 50.0, str(rep.get("total")))
check("结算 incomeTotal=200 / balance=150", rep.get("incomeTotal") == 200.0 and rep.get("balance") == 150.0)
check("结算 count 只计支出 1", rep.get("count") == 1)

# —— 隔离 ——
s, _, b = req("GET", "/api/entries?month=" + CUR, cookie=c2)
check("U2 看不到 U1 账目", jbody(b).get("total") == 0)
s, _, b = req("PUT", "/api/entries/%d" % e1["id"], {
    "amount": 1, "category": "餐饮", "payMethod": "微信",
    "spentAt": CUR + "-01T12:00", "note": "t",
}, cookie=c2)
check("U2 改 U1 账目 404", s == 404)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)