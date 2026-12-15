# -*- coding: utf-8 -*-
"""第九轮③回归：回收站（软删/恢复/彻底删/清空/30天自动清理）+ 整库备份/恢复（预览→确认只增）。
须对测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
另加 LEDGER_TRASH_PURGE_INTERVAL=2（验证到期自动清理线程）。
"""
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
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "ledger.db")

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
        resp = opener(r, data, timeout=60)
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


def add(cookie, amount, extra=None):
    body = {"amount": amount, "category": "餐饮", "payMethod": "微信",
            "spentAt": CUR + "-05T12:00", "note": "t"}
    if extra:
        body.update(extra)
    s, _, b = req("POST", "/api/entries", body, cookie=cookie)
    return s, jbody(b).get("entry", {})


def entries(cookie):
    s, _, b = req("GET", "/api/entries?month=%s&page=1&pageSize=200" % CUR, cookie=cookie)
    return jbody(b)


def trash(cookie):
    s, _, b = req("GET", "/api/trash", cookie=cookie)
    return s, jbody(b)


suffix = str(int(time.time()))[-6:]
U1, U2 = "t_xe" + suffix, "t_xf" + suffix
P = "pass1234abcd"

s, h, b = req("POST", "/api/auth/register", {"username": U1, "password": P})
c1 = sc(h)
check("注册 U1", s == 200 and bool(c1))
time.sleep(10.5)
s, h, b = req("POST", "/api/auth/register", {"username": U2, "password": P})
c2 = sc(h)
check("注册 U2", s == 200 and bool(c2))

_, e1 = add(c1, 35.5, {"tags": ["午餐"], "merchant": "测试商家", "reimburse": "pending"})
_, e2 = add(c1, 200, {"kind": "income", "category": "工资"})
_, e3 = add(c1, 20, {"category": "交通"})
_, e4 = add(c1, 15, {"category": "宠物"})
_, e5 = add(c1, 40, {"category": "购物"})
check("铺底 5 笔", all(e.get("id") for e in (e1, e2, e3, e4, e5)))

# —— 软删除：进回收站而非硬删 ——
check("删除 e5 200", req("DELETE", "/api/entries/%d" % e5["id"], cookie=c1)[0] == 200)
d = entries(c1)
check("列表不再含 e5", d["total"] == 4 and all(x["id"] != e5["id"] for x in d["entries"]))
s, _, b = req("GET", "/api/stats?month=" + CUR, cookie=c1)
check("统计即时回落（购物消失）", all(c["category"] != "购物" for c in jbody(b)["byCategory"]))
s, d = trash(c1)
check("回收站含 e5", s == 200 and d["count"] == 1 and d["entries"][0]["id"] == e5["id"])
check("keepDays=30 且带 deletedAt", d["keepDays"] == 30 and bool(d["entries"][0]["deletedAt"]))
check("已删账目不可编辑", req("PUT", "/api/entries/%d" % e5["id"],
      {"amount": 1, "category": "餐饮", "payMethod": "微信", "spentAt": CUR + "-05T12:00"}, cookie=c1)[0] == 404)
check("重复删除 404", req("DELETE", "/api/entries/%d" % e5["id"], cookie=c1)[0] == 404)
check("批量修改已删账目 404", req("POST", "/api/entries/bulk",
      {"action": "update", "ids": [e5["id"]], "category": "餐饮"}, cookie=c1)[0] == 404)

# —— 恢复 ——
s, _, b = req("POST", "/api/trash/%d/restore" % e5["id"], cookie=c1)
check("恢复 200 且返回账目", s == 200 and jbody(b)["entry"]["amount"] == 40)
check("恢复后回到列表", entries(c1)["total"] == 5)
check("恢复后回收站清空", trash(c1)[1]["count"] == 0)
check("重复恢复 404", req("POST", "/api/trash/%d/restore" % e5["id"], cookie=c1)[0] == 404)
check("恢复他人账目 404", req("POST", "/api/trash/%d/restore" % e1["id"], cookie=c2)[0] == 404)
check("未登入 trash 401", req("GET", "/api/trash")[0] == 401)
check("未登入 restore 401", req("POST", "/api/trash/1/restore")[0] == 401)
check("未登入 purge 401", req("DELETE", "/api/trash/1")[0] == 401)
check("未登入清空 401", req("DELETE", "/api/trash")[0] == 401)
check("彻底删除未删账目 404", req("DELETE", "/api/trash/%d" % e1["id"], cookie=c1)[0] == 404)

# —— 批量删除进回收站 + 自定义分类/导出联动 ——
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": [e3["id"], e4["id"]]}, cookie=c1)
check("批量删除 2 条", s == 200 and jbody(b)["affected"] == 2)
check("回收站 2 条", trash(c1)[1]["count"] == 2)
s, _, b = req("GET", "/api/meta", cookie=c1)
check("软删后自定义分类从 meta 消失", "宠物" not in jbody(b)["categories"])
s, _, b = req("GET", "/api/entries/export?month=" + CUR, cookie=c1)
check("导出不含软删账目", "宠物".encode() not in b)
s, _, b = req("GET", "/api/entries?month=%s&q=宠物" % CUR, cookie=c1)
check("关键词筛选不含软删账目", jbody(b)["total"] == 0)
check("彻底删除 e3", req("DELETE", "/api/trash/%d" % e3["id"], cookie=c1)[0] == 200)
check("重复彻底删除 404", req("DELETE", "/api/trash/%d" % e3["id"], cookie=c1)[0] == 404)
check("彻底删除他人回收站账目 404", req("DELETE", "/api/trash/%d" % e4["id"], cookie=c2)[0] == 404)
check("彻底删除 e4", req("DELETE", "/api/trash/%d" % e4["id"], cookie=c1)[0] == 200)
check("回收站已空", trash(c1)[1]["count"] == 0)

# —— 清空回收站 ——
req("DELETE", "/api/entries/%d" % e1["id"], cookie=c1)
req("DELETE", "/api/entries/%d" % e2["id"], cookie=c1)
s, _, b = req("DELETE", "/api/trash", cookie=c1)
check("清空回收站 purged=2", s == 200 and jbody(b)["purged"] == 2)
check("清空后列表剩 1 笔", entries(c1)["total"] == 1)

# —— 上限告警联动：删账降级 / 恢复回升 ——
s, _, b = req("POST", "/api/profile", {"nickname": "回收测试", "currency": "CNY", "monthlyLimit": 30}, cookie=c1)
check("设上限 30", s == 200)
_, b1 = add(c1, 12.5, {"tags": ["备份"], "merchant": "备份商家", "reimburse": "pending"})
_, b2 = add(c1, 88, {"kind": "income", "category": "工资"})
_, b3 = add(c1, 7, {"category": "备份分类"})
# 当前支出 e5(40)+b1(12.5)+b3(7)=59.5 → danger
s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=c1)
check("超上限 danger", any(a["level"] == "danger" and not a["acked"] for a in jbody(b)["alerts"]))
req("DELETE", "/api/entries/%d" % e5["id"], cookie=c1)   # 剩 19.5 < 80%
s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=c1)
check("软删后告警自动收起", all(a["acked"] for a in jbody(b)["alerts"]))
req("POST", "/api/trash/%d/restore" % e5["id"], cookie=c1)

# —— 30 天到期自动清理（直改测试库 deleted_at，worker 间隔 2s） ——
req("DELETE", "/api/entries/%d" % b2["id"], cookie=c1)
old = (NOW - timedelta(days=31)).isoformat(timespec="seconds")
conn = sqlite3.connect(DB, timeout=15)
conn.execute("UPDATE entries SET deleted_at=? WHERE id=?", (old, b2["id"]))
conn.commit()
conn.close()
time.sleep(3.5)
d = trash(c1)[1]
check("过期账目被自动清理", all(x["id"] != b2["id"] for x in d["entries"]))
conn = sqlite3.connect(DB, timeout=15)
n = conn.execute("SELECT COUNT(*) FROM entries WHERE id=?", (b2["id"],)).fetchone()[0]
conn.close()
check("过期账目已硬删出库", n == 0)

# —— 整库备份 ——
_, b4 = add(c1, 66, {"kind": "income", "category": "工资"})   # 备份含收入样本
s, _, b = req("POST", "/api/recurring", {"amount": 100, "category": "居住", "payMethod": "银行卡",
                                        "dayOfMonth": 28, "note": "房租"}, cookie=c1)
r1 = jbody(b).get("rule", {})
s, _, b = req("POST", "/api/recurring", {"amount": 15, "category": "通讯", "payMethod": "支付宝",
                                        "dayOfMonth": 27}, cookie=c1)
r2 = jbody(b).get("rule", {})
req("PUT", "/api/recurring/%d" % r2["id"], {"active": False}, cookie=c1)
check("周期规则铺底", bool(r1.get("id")) and bool(r2.get("id")))

req("DELETE", "/api/entries/%d" % b3["id"], cookie=c1)   # 备份应排除回收站账目
s, h, b = req("GET", "/api/backup", cookie=c1)
bk = jbody(b)
check("备份 200 + attachment 文件名", s == 200
      and ("ledger-backup-%s.json" % NOW.strftime("%Y%m%d")) in h.get("Content-Disposition", ""))
check("备份标识 app/version", bk.get("app") == "ledger" and bk.get("version") == 1)
check("备份含 3 笔存活账目（排除回收站）", len(bk.get("entries", [])) == 3
      and all(x["id"] != b3["id"] for x in bk["entries"]))
check("备份含 2 条周期规则（含暂停状态）", len(bk.get("recurring", [])) == 2
      and any(x["id"] == r2["id"] and x["active"] is False for x in bk["recurring"]))
check("备份含个人设置段", bk.get("profile", {}).get("nickname") == "回收测试"
      and "categoryBudgets" in bk["profile"] and "theme" in bk["profile"])
check("备份未截断标记", bk.get("truncated") is False)
req("POST", "/api/trash/%d/restore" % b3["id"], cookie=c1)
s, _, b = req("GET", "/api/backup", cookie=c1)
bk = jbody(b)
check("恢复后备份 4 笔", len(bk["entries"]) == 4)
check("未登入备份 401", req("GET", "/api/backup")[0] == 401)

# —— 恢复：预览 → 确认（只增不覆盖） ——
s, _, b = req("POST", "/api/backup/restore", {"backup": bk, "confirm": False}, cookie=c1)
pv = jbody(b)
check("预览 200 未入账", s == 200 and pv["confirmed"] is False and pv["validEntries"] == 4
      and pv["validRules"] == 2 and entries(c1)["total"] == 4)
s, _, b = req("POST", "/api/backup/restore", {"backup": bk, "confirm": True}, cookie=c1)
rs = jbody(b)
check("确认导入 4 账目 2 规则", s == 200 and rs["confirmed"] is True
      and rs["importedEntries"] == 4 and rs["importedRules"] == 2)
d = entries(c1)
check("只增不覆盖：列表翻倍到 8", d["total"] == 8)
check("导入来源标记 backup", len([x for x in d["entries"] if x["source"] == "backup"]) == 4)
cp = [x for x in d["entries"] if x["source"] == "backup" and x["amount"] == 12.5][0]
check("导入保留标签/商家/报销", cp["tags"] == ["备份"] and cp["merchant"] == "备份商家"
      and cp["reimburse"] == "pending")
check("导入保留收入类型", any(x["source"] == "backup" and x["kind"] == "income" for x in d["entries"]))
s, _, b = req("GET", "/api/recurring", cookie=c1)
check("规则翻倍到 4 且暂停状态保留", len(jbody(b)["rules"]) == 4
      and len([r for r in jbody(b)["rules"] if not r["active"]]) == 2)
check("profile 段不自动应用", rs.get("profileApplied") is False)

# —— 校验与限额 ——
check("缺 backup 400", req("POST", "/api/backup/restore", {"confirm": False}, cookie=c1)[0] == 400)
bad = dict(bk, app="other")
check("app 不符 400", req("POST", "/api/backup/restore", {"backup": bad}, cookie=c1)[0] == 400)
bad = dict(bk, version=2)
check("version 不符 400", req("POST", "/api/backup/restore", {"backup": bad}, cookie=c1)[0] == 400)
bad = dict(bk, entries="x")
check("entries 非列表 400", req("POST", "/api/backup/restore", {"backup": bad}, cookie=c1)[0] == 400)
bad = dict(bk, entries=[{}] * 5001)
check("超过 5000 账目 400", req("POST", "/api/backup/restore", {"backup": bad}, cookie=c1)[0] == 400)
bad = dict(bk, recurring=[{}] * 101)
check("超过 100 规则 400", req("POST", "/api/backup/restore", {"backup": bad}, cookie=c1)[0] == 400)
check("空请求体 413", req("POST", "/api/backup/restore", cookie=c1)[0] == 413)
check("超 8MB 413", req("POST", "/api/backup/restore", raw=b"a" * (8 * 1024 * 1024 + 64), cookie=c1)[0] == 413)
check("未登入恢复 401", req("POST", "/api/backup/restore", {"backup": bk})[0] == 401)

# —— 逐条校验：坏行跳过、好行入账、uploadId 置空 ——
one_bad = dict(bk, entries=[
    {"amount": -1, "category": "餐饮", "payMethod": "微信", "spentAt": CUR + "-05T12:00"},
    {"amount": 9.9, "category": "餐饮", "payMethod": "微信", "spentAt": CUR + "-05T12:00", "uploadId": 999999},
], recurring=[])
s, _, b = req("POST", "/api/backup/restore", {"backup": one_bad, "confirm": False}, cookie=c1)
pv = jbody(b)
check("坏行预览计数", s == 200 and pv["validEntries"] == 1 and pv["errorEntries"] == 1
      and pv["errors"][0]["index"] == 1)
s, _, b = req("POST", "/api/backup/restore", {"backup": one_bad, "confirm": True}, cookie=c1)
check("坏行跳过好行入账", s == 200 and jbody(b)["importedEntries"] == 1)
d = entries(c1)
new9 = [x for x in d["entries"] if x["amount"] == 9.9][0]
check("跨库 uploadId 置空", new9["uploadId"] is None and "receipt" not in new9)

# —— 跨账号恢复隔离 ——
before1 = entries(c1)["total"]
s, _, b = req("POST", "/api/backup/restore", {"backup": bk, "confirm": True}, cookie=c2)
check("U2 恢复 U1 备份成功", s == 200 and jbody(b)["importedEntries"] == 4)
check("U2 得到自己的副本", entries(c2)["total"] == 4)
check("U1 账目不受影响", entries(c1)["total"] == before1)
s, _, b = req("GET", "/api/profile", cookie=c2)
check("U2 个人设置未被备份覆盖", jbody(b)["nickname"] != "回收测试")

# —— 页面与资产 ——
s, _, b = req("GET", "/trash", cookie=c1)
check("回收站页 200", s == 200 and b"trashList" in b and b"emptyBtn" in b)
check("回收站页未登入跳转", req("GET", "/trash", follow=False)[0] in (302, 303))
s, _, b = req("GET", "/static/trash.js")
check("trash.js 关键逻辑", b"/api/trash" in b and b"data-restore" in b and b"data-purge" in b)
s, _, b = req("GET", "/ledger", cookie=c1)
check("流水页含回收站入口", s == 200 and b"trashBtn" in b and b'href="/trash"' in b)
s, _, b = req("GET", "/profile", cookie=c1)
check("个人页含备份卡片", s == 200 and b"backupBtn" in b and b"restoreFile" in b
      and b"restorePreviewBtn" in b and b"restoreConfirmBtn" in b and b"/api/backup" in b)
s, _, b = req("GET", "/static/profile.js")
check("profile.js 备份恢复逻辑", b"/api/backup/restore" in b and b"FileReader" in b
      and b"8 * 1024 * 1024" in b and b"doRestore" in b)
s, _, b = req("GET", "/", cookie=c1)
check("首页含回收站 tile", s == 200 and "/trash".encode() in b and "回收站与备份".encode() in b)
s, _, b = req("GET", "/static/style.css")
check("CSS 含第九轮③样式", b".backup-restore" in b and b"#trashList" in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)