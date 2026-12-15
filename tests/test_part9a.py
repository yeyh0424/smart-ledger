# -*- coding: utf-8 -*-
"""第九轮①回归：分类月预算（设置/校验/超支告警/收起/隔离/前端）。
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


def add(cookie, amount, day, extra=None):
    body = {"amount": amount, "category": "餐饮", "payMethod": "微信",
            "spentAt": day + "T12:00", "note": "t"}
    if extra:
        body.update(extra)
    s, _, b = req("POST", "/api/entries", body, cookie=cookie)
    return s, jbody(b).get("entry", {})


def set_profile(cookie, **kw):
    body = {"nickname": "预算测试", "currency": "CNY"}
    body.update(kw)
    s, _, b = req("POST", "/api/profile", body, cookie=cookie)
    return s, jbody(b)


def cat_alerts(cookie, month=CUR):
    s, _, b = req("GET", "/api/alerts?month=" + month, cookie=cookie)
    return s, jbody(b)


def unacked_cats(d):
    return [a for a in d.get("catAlerts", []) if not a["acked"]]


suffix = str(int(time.time()))[-6:]
U1, U2 = "t_xa" + suffix, "t_xb" + suffix
P = "pass1234abcd"

s, h, b = req("POST", "/api/auth/register", {"username": U1, "password": P})
c1 = sc(h)
check("注册 U1", s == 200 and bool(c1))
time.sleep(10.5)
s, h, b = req("POST", "/api/auth/register", {"username": U2, "password": P})
c2 = sc(h)
check("注册 U2", s == 200 and bool(c2))

# —— 默认与校验 ——
s, _, b = req("GET", "/api/profile", cookie=c1)
check("默认 categoryBudgets 为空对象", s == 200 and jbody(b).get("categoryBudgets") == {})
s, _ = set_profile(c1, categoryBudgets=[1, 2])
check("预算非对象 400", s == 400)
s, _ = set_profile(c1, categoryBudgets={"分类%d" % i: 10 for i in range(51)})
check("超过 50 个分类 400", s == 400)
s, _ = set_profile(c1, categoryBudgets={"一二三四五六七八九十甲乙丙": 10})
check("分类名超长 400", s == 400)
s, _ = set_profile(c1, categoryBudgets={"": 10})
check("空分类名 400", s == 400)
s, _ = set_profile(c1, categoryBudgets={"餐饮": "abc"})
check("预算非数字 400", s == 400)
s, _ = set_profile(c1, categoryBudgets={"餐饮": -5})
check("负预算 400", s == 400)
s, _ = set_profile(c1, categoryBudgets={"餐饮": 2e9})
check("超 10 亿预算 400", s == 400)
s, d = set_profile(c1, categoryBudgets={"餐饮": 0, "交通": "", "购物": None})
check("0/空/None 表示取消", s == 200 and d.get("categoryBudgets") == {})
s, d = set_profile(c1, categoryBudgets={"餐饮": 12.346})
check("预算保留两位小数", s == 200 and d.get("categoryBudgets", {}).get("餐饮") == 12.35)

# —— 设置预算并在 meta/stats 透出 ——
s, d = set_profile(c1, categoryBudgets={"餐饮": 100, "交通": 50})
check("设置餐饮 100/交通 50", s == 200 and d["categoryBudgets"] == {"餐饮": 100, "交通": 50})
s, _, b = req("GET", "/api/meta", cookie=c1)
check("meta 透出 categoryBudgets", s == 200 and jbody(b).get("categoryBudgets") == {"餐饮": 100, "交通": 50})
s, _, b = req("GET", "/api/stats?month=" + CUR, cookie=c1)
check("stats 透出 categoryBudgets", s == 200 and jbody(b).get("categoryBudgets") == {"餐饮": 100, "交通": 50})
s, d = set_profile(c1)   # 不传预算键
check("不传预算键保留原值", s == 200 and d["categoryBudgets"] == {"餐饮": 100, "交通": 50})

# —— 未达预算不告警 ——
_, e1 = add(c1, 60, CUR + "-02")
s, d = cat_alerts(c1)
check("60% 未达预算无告警", s == 200 and unacked_cats(d) == [])

# —— 达到 100% 告警 ——
_, e2 = add(c1, 40, CUR + "-03")
s, d = cat_alerts(c1)
ca = unacked_cats(d)
check("100% 触发分类告警", len(ca) == 1 and ca[0]["category"] == "餐饮")
check("告警字段正确", ca and ca[0]["percent"] == 100 and ca[0]["total"] == 100 and ca[0]["budget"] == 100)
aid = ca[0]["id"] if ca else 0

# —— 知道了（收起） ——
s, _, b = req("POST", "/api/alerts/cat/%d/ack" % aid, cookie=c1)
check("分类告警 ack 200", s == 200)
s, d = cat_alerts(c1)
check("ack 后不再亮起", unacked_cats(d) == [])

# —— 占比上升重新亮起 ——
_, e3 = add(c1, 10, CUR + "-04")
s, d = cat_alerts(c1)
ca = unacked_cats(d)
check("110% 重新亮起", len(ca) == 1 and ca[0]["percent"] == 110)
aid2 = ca[0]["id"] if ca else 0
check("同一分类同月仅一条（UPSERT）", aid2 == aid)

# —— 删账回落到预算内自动收起 ——
req("POST", "/api/alerts/cat/%d/ack" % aid, cookie=c1)
req("DELETE", "/api/entries/%d" % e3["id"], cookie=c1)
req("DELETE", "/api/entries/%d" % e2["id"], cookie=c1)   # 回到 60%
s, d = cat_alerts(c1)
check("回落到预算内自动收起", unacked_cats(d) == [])

# —— 修改账目金额触发 ——
s, _, b = req("PUT", "/api/entries/%d" % e1["id"],
              {"amount": 120, "category": "餐饮", "payMethod": "微信", "spentAt": CUR + "-02T12:00"}, cookie=c1)
check("改金额到 120% 200", s == 200)
s, d = cat_alerts(c1)
ca = unacked_cats(d)
check("改账触发重新亮起", len(ca) == 1 and ca[0]["percent"] == 120)

# —— 批量删除联动 ——
_, e4 = add(c1, 5, CUR + "-05")
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": [e1["id"], e4["id"]]}, cookie=c1)
check("批量删除 200", s == 200)
s, d = cat_alerts(c1)
check("批量删后回落自动收起", unacked_cats(d) == [])

# —— 取消预算自动收起 ——
_, e5 = add(c1, 60, CUR + "-06", {"category": "交通"})
s, d = cat_alerts(c1)
check("交通 120% 告警", any(a["category"] == "交通" and a["percent"] == 120 for a in unacked_cats(d)))
s, d = set_profile(c1, categoryBudgets={"餐饮": 100})   # 取消交通预算
check("取消交通预算保存 200", s == 200 and "交通" not in d["categoryBudgets"])
s, d = cat_alerts(c1)
check("取消预算后交通告警收起", not any(a["category"] == "交通" for a in unacked_cats(d)))

# —— 与总额上限告警并存 ——
s, d = set_profile(c1, categoryBudgets={"餐饮": 10}, monthlyLimit=50)
_, e6 = add(c1, 30, CUR + "-07")
s, d = cat_alerts(c1)
check("总额 danger 与分类告警并存",
      any(a["level"] == "danger" and not a["acked"] for a in d.get("alerts", []))
      and any(a["category"] == "餐饮" for a in unacked_cats(d)))

# —— 隔离与鉴权 ——
s, d = cat_alerts(c2)
check("U2 无分类告警", s == 200 and d.get("catAlerts") == [])
check("U2 ack U1 告警 404", req("POST", "/api/alerts/cat/%d/ack" % aid, cookie=c2)[0] == 404)
check("不存在告警 404", req("POST", "/api/alerts/cat/99999999/ack", cookie=c1)[0] == 404)
check("未登入 alerts 401", req("GET", "/api/alerts?month=" + CUR)[0] == 401)
check("未登入 cat ack 401", req("POST", "/api/alerts/cat/1/ack")[0] == 401)

# —— 软删账目不计入分类预算（第九轮③联动） ——
s, d = set_profile(c2, categoryBudgets={"餐饮": 100})
_, u2e = add(c2, 150, CUR + "-03")
s, d = cat_alerts(c2)
check("U2 超预算告警", len(unacked_cats(d)) == 1)
req("DELETE", "/api/entries/%d" % u2e["id"], cookie=c2)
s, d = cat_alerts(c2)
check("删除（进回收站）后告警收起", unacked_cats(d) == [])
s, _, b = req("POST", "/api/trash/%d/restore" % u2e["id"], cookie=c2)
check("恢复账目 200", s == 200)
s, d = cat_alerts(c2)
check("恢复后告警记录回到 150%（占比未升不重复打扰）",
      any(a["category"] == "餐饮" and a["percent"] == 150 for a in d.get("catAlerts", [])))
_, u2e2 = add(c2, 10, CUR + "-04")
s, d = cat_alerts(c2)
check("恢复后继续超支（160%）重新亮起", len(unacked_cats(d)) == 1 and unacked_cats(d)[0]["percent"] == 160)

# —— 前端资产 ——
s, _, b = req("GET", "/profile", cookie=c1)
check("profile 页含预算网格", s == 200 and b"budgetGrid" in b and b"budgetSec" in b)
s, _, b = req("GET", "/static/profile.js")
check("profile.js 预算收集/提交", b"collectBudgets" in b and b"categoryBudgets" in b and b"renderBudgetGrid" in b)
s, _, b = req("GET", "/static/home.js")
check("home.js 迷你进度/分类横幅", b"chip-budget" in b and b"mini-progress" in b
      and b"catAlerts" in b and b"data-cack" in b and b"/api/alerts/cat/" in b)
s, _, b = req("GET", "/static/style.css")
check("CSS 含第九轮①样式", b".budget-grid" in b and b".mini-progress" in b and b".alert-line" in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)