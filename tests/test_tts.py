# -*- coding: utf-8 -*-
"""MOSS 语音播报回归：摘要文字 / WAV 合成 / 缓存 / 并发保护 / 鉴权。
默认对 staging 实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
（需本机 MOSS 服务 8801 在线；生产实测后须跑 cleanup_test_users.py 并重启清 IP 计数）
"""
import json
import os
import sys
import time
import threading
import urllib.request
import urllib.error
from urllib.parse import quote

BASE = os.environ.get("LEDGER_TEST_BASE", "http://127.0.0.1:8899")
PASSED = []
FAILED = []


def req(method, path, body=None, cookie=None, timeout=200):
    r = urllib.request.Request(BASE + quote(path, safe="/?&=%"), method=method)
    r.add_header("Content-Type", "application/json")
    if cookie:
        r.add_header("Cookie", cookie)
    data = json.dumps(body).encode() if body is not None else None
    try:
        resp = urllib.request.urlopen(r, data, timeout=timeout)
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


# 1. 未登入 401
s, _, b = req("GET", "/api/tts/summary")
check("未登入 401", s == 401)

# 2. 注册测试账号（t_u 前缀，cleanup 可清）
suffix = str(int(time.time()))[-6:]
U = "t_u" + suffix
s, h, b = req("POST", "/api/auth/register", {"username": U, "password": "pass1234abcd"})
c1 = sc(h)
check("注册", s == 200 and bool(c1))

# 3. 坏月份 400
s, _, b = req("GET", "/api/tts/summary?month=2026-13", cookie=c1)
check("坏月份 400", s == 400)

# 4. 空月份文字
s, _, b = req("GET", "/api/tts/summary?month=2026-12&format=text", cookie=c1)
d = jbody(b)
check("空月份文字", s == 200 and "还没有记账记录" in d.get("text", ""), str(d))

# 5. 记两笔支出一笔收入
E = {"amount": 50.55, "category": "餐饮", "payMethod": "微信", "spentAt": "2026-12-10T12:30"}
s, _, b = req("POST", "/api/entries", E, cookie=c1)
check("记账支出1", s == 200)
s, _, b = req("POST", "/api/entries", dict(E, spentAt="2026-12-11T18:00"), cookie=c1)
check("记账支出2", s == 200)
s, _, b = req("POST", "/api/entries",
              {"kind": "income", "amount": 300, "category": "工资", "payMethod": "银行卡",
               "spentAt": "2026-12-01T09:00"}, cookie=c1)
check("记账收入", s == 200)

# 6. 摘要文字内容
s, _, b = req("GET", "/api/tts/summary?month=2026-12&format=text", cookie=c1)
d = jbody(b)
text = d.get("text", "")
check("摘要含支出合计", s == 200 and "支出合计101.1元" in text, text)
check("摘要含收入结余", "收入300元" in text and "结余198.9元" in text, text)
check("摘要含最大分类", "最大支出分类是餐饮" in text, text)
check("摘要长度上限", len(text) <= 500)

# 7. 真实 WAV 合成（走本机 MOSS 8801）
t0 = time.time()
s, h, b = req("GET", "/api/tts/summary?month=2026-12", cookie=c1)
check("WAV 200 RIFF", s == 200 and b[:4] == b"RIFF" and len(b) > 10000,
      "status=%s len=%s" % (s, len(b)))
print("     首次合成耗时 %.1fs，WAV %d 字节" % (time.time() - t0, len(b)))
first_wav = b

# 8. 缓存命中应显著快于首次
t0 = time.time()
s, h, b = req("GET", "/api/tts/summary?month=2026-12", cookie=c1)
check("缓存命中", s == 200 and b == first_wav and time.time() - t0 < 2)

# 9. 并发两个未缓存月份：串行锁/冷却 → 一条 200 一条 429
results = {}
def hit(month, tag):
    results[tag] = req("GET", "/api/tts/summary?month=" + month, cookie=c1)[0]
t1 = threading.Thread(target=hit, args=("2026-11", "a"))
t2 = threading.Thread(target=hit, args=("2026-10", "b"))
t1.start(); t2.start(); t1.join(); t2.join()
check("并发 200+429", sorted(results.values()) == [200, 429], str(results))

# 10. 被拒月份稍后重试应成功
time.sleep(5.2)
retry = "2026-11" if results["a"] == 429 else "2026-10"
s, h, b = req("GET", "/api/tts/summary?month=" + retry, cookie=c1)
check("忙碌后重试 200", s == 200 and b[:4] == b"RIFF")

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)