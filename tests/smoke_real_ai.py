# -*- coding: utf-8 -*-
"""真实 AI 冒烟（手动运行，非回归）：对生产 8799 上传文本小票 + 既有图片，
走完整 识别→草稿→确认入账 流程。跑完请执行 cleanup_test_users.py。
CPU 推理较慢，单文件最长等 10 分钟。
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8799"
RECEIPT = (
    "永辉超市 购物小票\n"
    "门店：杭州滨江店\n"
    "时间：2026-12-14 18:32\n"
    "商品：蔬菜、牛奶、鸡蛋\n"
    "合计：86.50 元\n"
    "实付：86.50 元\n"
    "支付方式：支付宝\n"
)
# 任意二维码 PNG 即可（图片识别冒烟用）；可用环境变量 LEDGER_QR_PNG 指定
QR_PNG = os.environ.get("LEDGER_QR_PNG", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "qr.png"))


def req(method, path, body=None, cookie=None, ctype="application/json", raw=False):
    r = urllib.request.Request(BASE + path, method=method)
    r.add_header("Content-Type", ctype)
    if cookie:
        r.add_header("Cookie", cookie)
    data = (body if raw else json.dumps(body).encode()) if body is not None else None
    try:
        resp = urllib.request.urlopen(r, data, timeout=30)
        return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def multipart(files):
    b = "----ledgerSmokeBoundary"
    body = b""
    for fname, ctype, content in files:
        body += ('--%s\r\nContent-Disposition: form-data; name="files"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                 % (b, fname, ctype)).encode("utf-8")
        body += content + b"\r\n"
    body += ("--%s--\r\n" % b).encode()
    return body, "multipart/form-data; boundary=" + b


u = "pubt%d" % (int(time.time()) % 100000)
s, h, b = req("POST", "/api/auth/register", {"username": u, "password": "smoketest1234"})
cookie = h.get("Set-Cookie", "").split(";")[0]
assert s == 200, b
print("registered", u)

files = [("小票.txt", "text/plain", RECEIPT.encode("utf-8"))]
if os.path.isfile(QR_PNG):
    with open(QR_PNG, "rb") as f:
        files.append(("二维码.png", "image/png", f.read()))
body, ct = multipart(files)
s, _, b = req("POST", "/api/uploads", body, cookie=cookie, ctype=ct, raw=True)
print("upload:", s, b.decode("utf-8"))
assert s == 200

deadline = time.time() + 600
while time.time() < deadline:
    s, _, b = req("GET", "/api/uploads", cookie=cookie)
    ups = json.loads(b)["uploads"]
    states = [(x["filename"], x["status"], x["error"]) for x in ups]
    print("states:", states, flush=True)
    if all(x["status"] in ("done", "failed") for x in ups):
        break
    time.sleep(5)

s, _, b = req("GET", "/api/drafts?status=pending", cookie=cookie)
drafts = json.loads(b)["drafts"]
print("drafts:", json.dumps(drafts, ensure_ascii=False, indent=1))

ok = True
for d in drafts:
    payload = {"spentAt": d["spentAt"] or "2026-12-14T18:32"}
    if d["amount"] is None:
        payload["amount"] = 1
        payload["note"] = (d["note"] or "") + "（金额未识别，人工补 1 元测试）"
    s, _, b = req("POST", "/api/drafts/%d/confirm" % d["id"], payload, cookie=cookie)
    print("confirm draft", d["id"], "->", s, b.decode("utf-8")[:200])
    ok = ok and s == 200

s, _, b = req("GET", "/api/stats?month=2026-12", cookie=cookie)
print("stats:", b.decode("utf-8"))
print("SMOKE", "OK" if ok else "PARTIAL")
sys.exit(0 if ok else 1)