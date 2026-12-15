# -*- coding: utf-8 -*-
"""第五部分回归：月上限 80% 预警 / 100% 告警 / 横幅收起 / 降级 / 隔离。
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
CUR = datetime.now(BJT).strftime("%Y-%m")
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


def add(cookie, amount, note="t"):
    s, _, b = req("POST", "/api/entries", {
        "amount": amount, "category": "餐饮", "payMethod": "微信",
        "spentAt": CUR + "-01T12:00", "note": note,
    }, cookie=cookie)
    return s, jbody(b)


def alerts(cookie):
    s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=cookie)
    return s, jbody(b).get("alerts", [])


def unacked(cookie):
    return [a for a in alerts(cookie)[1] if not a["acked"]]


def set_limit(cookie, limit):
    return req("POST", "/api/profile", {
        "nickname": "测试", "currency": "CNY", "monthlyLimit": limit,
    }, cookie=cookie)


def multipart(files):
    b = "----ledgerTestBoundaryP5"
    body = b""
    for fname, ctype, content in files:
        body += ('--%s\r\nContent-Disposition: form-data; name="files"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                 % (b, fname, ctype)).encode("utf-8")
        body += content + b"\r\n"
    body += ("--%s--\r\n" % b).encode()
    return body, "multipart/form-data; boundary=" + b


suffix = str(int(time.time()))[-6:]
U1, U2, U3 = "t_u" + suffix, "t_v" + suffix, "t_w" + suffix
P = "pass1234abcd"

s, h, b = req("POST", "/api/auth/register", {"username": U1, "password": P})
c1 = sc(h)
check("注册 U1", s == 200 and bool(c1))
time.sleep(10.5)
s, h, b = req("POST", "/api/auth/register", {"username": U2, "password": P})
c2 = sc(h)
check("注册 U2", s == 200 and bool(c2))
time.sleep(10.5)
s, h, b = req("POST", "/api/auth/register", {"username": U3, "password": P})
c3 = sc(h)
check("注册 U3", s == 200 and bool(c3))

# 未登入防护
s, _, b = req("GET", "/api/alerts")
check("未登入 GET alerts 401", s == 401)
s, _, b = req("POST", "/api/alerts/1/ack")
check("未登入 ack 401", s == 401)

# 非法月份
s, _, b = req("GET", "/api/alerts?month=2026-13", cookie=c1)
check("非法月份 400", s == 400)

# U1 设上限 100
s, _, b = set_limit(c1, 100)
check("设上限 100", s == 200 and jbody(b).get("monthlyLimit") == 100)

# 70% 无提醒
add(c1, 70)
check("70% 无提醒", len(alerts(c1)[1]) == 0)

# 85% → warn
add(c1, 15)
a = alerts(c1)[1]
check("85% 触发 warn", len(a) == 1 and a[0]["level"] == "warn" and a[0]["percent"] == 85.0, str(a))
warn_id = a[0]["id"]

# 95% → warn 刷新不重复
add(c1, 10)
a = alerts(c1)[1]
check("95% warn 刷新不重复", len(a) == 1 and a[0]["percent"] == 95.0)

# 收起 warn
s, _, b = req("POST", "/api/alerts/%d/ack" % warn_id, cookie=c1)
check("ack 200", s == 200)
check("收起后无未读", len(unacked(c1)) == 0)

# 105% → danger
add(c1, 10)
a = alerts(c1)[1]
danger = [x for x in a if x["level"] == "danger"]
check("105% 触发 danger", len(danger) == 1 and danger[0]["percent"] == 105.0, str(a))
danger_id = danger[0]["id"]
check("danger 未读", not danger[0]["acked"])

# 110% → danger 刷新并重新亮起
add(c1, 5)
a = alerts(c1)[1]
danger = [x for x in a if x["level"] == "danger"][0]
check("110% danger 刷新", danger["percent"] == 110.0 and not danger["acked"])

# 上限调低到 50 → 立即重新告警（220%）
s, _, b = req("POST", "/api/alerts/%d/ack" % danger_id, cookie=c1)
set_limit(c1, 50)
a = unacked(c1)
check("调低上限立即告警", len(a) == 1 and a[0]["level"] == "danger" and a[0]["percent"] == 220.0, str(a))

# 上限调高到 10000 → 旧提醒自动收起
set_limit(c1, 10000)
check("调高上限自动收起", len(unacked(c1)) == 0)

# 删账降级：U3 设上限 100，记 85 → warn；删掉 → 自动收起
set_limit(c3, 100)
s, d = add(c3, 85)
eid3 = d["entry"]["id"]
a = unacked(c3)
check("U3 85% warn", len(a) == 1 and a[0]["level"] == "warn")
s, _, b = req("DELETE", "/api/entries/%d" % eid3, cookie=c3)
check("删账 200", s == 200)
check("删账后提醒收起", len(unacked(c3)) == 0)

# PUT 改账触发：U3 记 50 后改成 90 → warn
s, d = add(c3, 50)
eid3b = d["entry"]["id"]
check("50% 无提醒", len(unacked(c3)) == 0)
s, _, b = req("PUT", "/api/entries/%d" % eid3b, {
    "amount": 90, "category": "餐饮", "payMethod": "微信",
    "spentAt": CUR + "-01T12:00", "note": "t",
}, cookie=c3)
check("PUT 200", s == 200)
a = unacked(c3)
check("改账 90% 触发 warn", len(a) == 1 and a[0]["percent"] == 90.0, str(a))

# 无上限不提醒
s, d = add(c2, 999999)
big_id = d["entry"]["id"]
check("无上限不提醒", len(alerts(c2)[1]) == 0)
req("DELETE", "/api/entries/%d" % big_id, cookie=c2)   # 清掉大额，避免污染后续 OCR 断言

# OCR 确认入账触发：U2 设上限 10，mock 识别 12.34 → danger
set_limit(c2, 10)
body, ct = multipart([("小票.txt", "text/plain", "午餐 12 元".encode("utf-8"))])
s, _, b = req("POST", "/api/uploads", body, cookie=c2, ctype=ct, raw=True)
check("U2 上传 200", s == 200)
did = None
for _ in range(30):
    s, _, b = req("GET", "/api/drafts?status=pending", cookie=c2)
    ds = jbody(b).get("drafts", [])
    if ds:
        did = ds[0]["id"]
        break
    time.sleep(0.3)
check("U2 草稿生成", did is not None)
s, _, b = req("POST", "/api/drafts/%d/confirm" % did,
              {"spentAt": CUR + "-01T12:00"}, cookie=c2)
check("U2 确认入账 200", s == 200)
a = unacked(c2)
check("OCR 入账触发 danger", len(a) == 1 and a[0]["level"] == "danger" and a[0]["percent"] == 123.4, str(a))

# 隔离
s, _, b = req("POST", "/api/alerts/%d/ack" % warn_id, cookie=c2)
check("U2 ack 他人提醒 404", s == 404)
s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=c3)
check("U3 只见自己的提醒", all(x["percent"] == 90.0 for x in jbody(b).get("alerts", [])))

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)