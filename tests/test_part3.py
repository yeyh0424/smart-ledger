# -*- coding: utf-8 -*-
"""第三部分回归：多文件上传 / 识别草稿 / 确认入账 / 隔离。
须对 mock 测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
"""
import base64
import json
import sys
import time
import urllib.request
import urllib.error
from urllib.parse import quote

BASE = "http://127.0.0.1:8899"
PASSED = []
FAILED = []
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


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


def multipart(files):
    b = "----ledgerTestBoundary123"
    body = b""
    for fname, ctype, content in files:
        body += ('--%s\r\nContent-Disposition: form-data; name="files"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                 % (b, fname, ctype)).encode("utf-8")
        body += content + b"\r\n"
    body += ("--%s--\r\n" % b).encode()
    return body, "multipart/form-data; boundary=" + b


def upload(files, cookie):
    body, ct = multipart(files)
    return req("POST", "/api/uploads", body, cookie=cookie, ctype=ct, raw=True)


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
for m, p in (("GET", "/api/uploads"), ("GET", "/api/drafts"), ("GET", "/api/ai/status"),
             ("POST", "/api/uploads"), ("POST", "/api/drafts/1/confirm"),
             ("POST", "/api/drafts/1/discard"), ("DELETE", "/api/uploads/1")):
    s, _, b = req(m, p, {} if m == "POST" else None)
    check("未登入 %s %s 401" % (m, p), s == 401)

# AI 状态（mock）
s, _, b = req("GET", "/api/ai/status", cookie=c1)
check("ai/status mock", s == 200 and jbody(b).get("mock") is True)

# 多文件上传：png + txt + 拒收 exe
s, _, b = upload([("小票.png", "image/png", PNG),
                  ("账单.txt", "text/plain", "午餐 35 元 微信支付 2026-12-14".encode("utf-8")),
                  ("病毒.exe", "application/octet-stream", b"MZxxxx")], c1)
d = jbody(b)
check("上传 2 收 1 拒", s == 200 and len(d.get("uploads", [])) == 2
      and len(d.get("rejected", [])) == 1, str(d))
up_ids = [u["id"] for u in d.get("uploads", [])]

# 等待识别完成（mock 即时）
done = False
for _ in range(30):
    s, _, b = req("GET", "/api/uploads", cookie=c1)
    ups = jbody(b).get("uploads", [])
    if ups and all(u["status"] == "done" for u in ups):
        done = True
        break
    time.sleep(0.3)
check("识别全部完成", done)

# 草稿
s, _, b = req("GET", "/api/drafts?status=pending", cookie=c1)
drafts = jbody(b).get("drafts", [])
check("2 条待确认草稿", len(drafts) == 2)
d1 = drafts[0]
check("mock 字段", d1.get("amount") == 12.34 and d1.get("category") == "餐饮"
      and d1.get("payMethod") == "微信" and d1.get("spentAt") is None, str(d1))
check("草稿带来源文件名", bool(d1.get("filename")))

# 缺时间确认 → 400；补全 → 200 且 source=ocr
s, _, b = req("POST", "/api/drafts/%d/confirm" % d1["id"], {}, cookie=c1)
check("缺时间确认 400", s == 400)
s, _, b = req("POST", "/api/drafts/%d/confirm" % d1["id"],
              {"spentAt": "2026-12-14T12:00", "amount": 35, "note": "午餐"}, cookie=c1)
d = jbody(b)
check("确认入账 200", s == 200 and d.get("entry", {}).get("source") == "ocr"
      and d.get("entry", {}).get("amount") == 35, str(d))
s, _, b = req("GET", "/api/stats?month=2026-12", cookie=c1)
check("统计含入账 35", jbody(b).get("total") == 35)
s, _, b = req("POST", "/api/drafts/%d/confirm" % d1["id"], {}, cookie=c1)
check("重复确认 404", s == 404)

# 丢弃另一条
d2 = [x for x in drafts if x["id"] != d1["id"]][0]
s, _, b = req("POST", "/api/drafts/%d/discard" % d2["id"], cookie=c1)
check("丢弃 200", s == 200)
s, _, b = req("GET", "/api/drafts?status=pending", cookie=c1)
check("待确认清空", len(jbody(b).get("drafts", [])) == 0)
s, _, b = req("GET", "/api/drafts?status=discarded", cookie=c1)
check("已丢弃可查", len(jbody(b).get("drafts", [])) == 1)

# 文件预览与隔离
img_up = [u for u in jbody(req("GET", "/api/uploads", cookie=c1)[2]).get("uploads", []) if u["isImage"]][0]
s, h, b = req("GET", "/api/uploads/%d/file" % img_up["id"], cookie=c1)
check("本人预览图片 200", s == 200 and b == PNG)
s, _, b = req("GET", "/api/uploads/%d/file" % img_up["id"], cookie=c2)
check("他人预览 404", s == 404)
s, _, b = req("GET", "/api/drafts?status=pending", cookie=c2)
check("U2 无草稿", len(jbody(b).get("drafts", [])) == 0)
s, _, b = req("POST", "/api/drafts/%d/confirm" % d2["id"], {"spentAt": "2026-12-14T12:00"}, cookie=c2)
check("U2 确认他人草稿 404", s == 404)
s, _, b = req("DELETE", "/api/uploads/%d" % img_up["id"], cookie=c2)
check("U2 删他人上传 404", s == 404)

# 删除上传（连带草稿与文件）
s, _, b = req("DELETE", "/api/uploads/%d" % img_up["id"], cookie=c1)
check("删除上传 200", s == 200)
s, _, b = req("GET", "/api/uploads/%d/file" % img_up["id"], cookie=c1)
check("删后文件 404", s == 404)

# 超大文件拒收 / 超数量拒收
s, _, b = upload([("big.txt", "text/plain", b"x" * (9 * 1024 * 1024))], c1)
check("9MB 文件拒收", s == 400 and "8MB" in jbody(b).get("rejected", [{}])[0].get("reason", ""))
s, _, b = upload([("f%d.txt" % i, "text/plain", b"hi") for i in range(11)], c1)
check("11 个文件 400", s == 400)
s, _, b = req("POST", "/api/uploads", b"not multipart", cookie=c1, ctype="text/plain", raw=True)
check("非 multipart 400", s == 400)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)