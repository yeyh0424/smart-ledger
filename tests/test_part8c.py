# -*- coding: utf-8 -*-
"""第八轮第三部分回归：批量删除/修改 + CSV 导入（预览→确认）+ 周期记账。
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
    if raw is not None:
        data = raw
    else:
        data = json.dumps(body).encode() if body is not None else None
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


def month_entries(cookie, page_size=200):
    s, _, b = req("GET", "/api/entries?month=%s&page=1&pageSize=%d" % (CUR, page_size), cookie=cookie)
    return jbody(b)


suffix = str(int(time.time()))[-6:]
U1, U2 = "t_w" + suffix, "t_x" + suffix
P = "pass1234abcd"

s, h, b = req("POST", "/api/auth/register", {"username": U1, "password": P})
c1 = sc(h)
check("注册 U1", s == 200 and bool(c1))
time.sleep(10.5)
s, h, b = req("POST", "/api/auth/register", {"username": U2, "password": P})
c2 = sc(h)
check("注册 U2", s == 200 and bool(c2))

# —— 铺底账目 ——
_, e1 = add(c1, 10, CUR + "-02")
_, e2 = add(c1, 20, CUR + "-03", {"tags": ["午餐"]})
_, e3 = add(c1, 30, CUR + "-04", {"category": "交通", "payMethod": "支付宝"})
_, e4 = add(c1, 40, CUR + "-05")
_, e5 = add(c1, 50, CUR + "-06")
_, u2e = add(c2, 60, CUR + "-05")
check("铺底 6 笔", all(e.get("id") for e in (e1, e2, e3, e4, e5, u2e)))

# —— 批量：参数校验 ——
s, _, b = req("POST", "/api/entries/bulk", {"action": "nuke", "ids": [e1["id"]]}, c1)
check("非法 action 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": []}, c1)
check("空 ids 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": "1,2"}, c1)
check("ids 非列表 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": list(range(1, 202))}, c1)
check("超过 200 条 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": ["abc"]}, c1)
check("非法编号 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk", {"action": "update", "ids": [e1["id"]]}, c1)
check("update 无字段 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk",
              {"action": "update", "ids": [e1["id"]], "category": "一二三四五六七八九十甲乙丙"}, c1)
check("超长分类 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk",
              {"action": "update", "ids": [e1["id"]], "reimburse": "paid"}, c1)
check("非法报销状态 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk",
              {"action": "update", "ids": [e1["id"]], "tags": ["a", "b", "c", "d", "e", "f"]}, c1)
check("超过 5 个标签 400", s == 400)
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": [99999999]}, c1)
check("不存在的账目 404", s == 404)
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": [e1["id"]]})
check("未登入批量 401", s == 401)

# —— 批量修改 ——
s, _, b = req("POST", "/api/entries/bulk",
              {"action": "update", "ids": [e1["id"], e2["id"]],
               "category": "交通", "tags": ["出差"], "reimburse": "pending"}, c1)
check("批量改 2 条", s == 200 and jbody(b).get("affected") == 2, b.decode("utf-8", "replace")[:120])
d = month_entries(c1)
byid = {e["id"]: e for e in d["entries"]}
check("e1 分类/标签/报销已改", byid[e1["id"]]["category"] == "交通"
      and byid[e1["id"]]["tags"] == ["出差"] and byid[e1["id"]]["reimburse"] == "pending")
check("e2 同步已改", byid[e2["id"]]["category"] == "交通" and byid[e2["id"]]["reimburse"] == "pending")
check("e3 不受影响", byid[e3["id"]]["tags"] == [] and byid[e3["id"]]["reimburse"] == "none")
s, _, b = req("POST", "/api/entries/bulk",
              {"action": "update", "ids": [e3["id"], u2e["id"]], "category": "购物"}, c1)
check("混入他人 id 只改本人", s == 200 and jbody(b).get("affected") == 1)
d2 = month_entries(c2)
check("U2 账目未被改（隔离）", d2["entries"][0]["category"] == "餐饮")

# —— 批量删除 + 告警联动 ——
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": [e4["id"], e5["id"]]}, c1)
check("批量删 2 条", s == 200 and jbody(b).get("affected") == 2)
d = month_entries(c1)
check("删除后剩 3 笔", d["total"] == 3, str(d["total"]))
base_sum = d["sum"]
s, _, b = req("POST", "/api/profile",
              {"nickname": "批量测试", "email": "", "currency": "CNY",
               "monthlyLimit": round(base_sum + 50, 2)}, c1)
check("设置上限", s == 200)
_, big = add(c1, round(base_sum + 100, 2), CUR + "-07")
s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=c1)
alerts = jbody(b)["alerts"]
check("超支告警亮起", any(a["level"] == "danger" and not a["acked"] for a in alerts))
s, _, b = req("POST", "/api/entries/bulk", {"action": "delete", "ids": [big["id"]]}, c1)
check("批量删大额账", s == 200)
s, _, b = req("GET", "/api/alerts?month=" + CUR, cookie=c1)
check("删后告警自动收起", all(a["acked"] for a in jbody(b)["alerts"]))

# —— CSV 导入 ——
s, h, b = req("GET", "/api/entries/import/template", cookie=c1)
check("模板下载 200", s == 200 and b.startswith(b"\xef\xbb\xbf")
      and "attachment" in h.get("Content-Disposition", ""))
check("模板含表头与示例", "时间,类型,金额,分类".encode() in b and "示例商家".encode() in b)
check("模板未登入 401", req("GET", "/api/entries/import/template")[0] == 401)

CSV1 = ("时间,类型,金额,分类,商家/地点,支付方式,标签,报销状态,备注\n"
        "%s-08 09:15,支出,15.50,餐饮,导入商家A,微信,午餐、出差,待报销,导入备注A\n"
        "%s-08 10:00,收入,8000,工资,,银行卡,,,导入工资\n"
        "%s-09 11:00,支出,abc,购物,坏行,现金,,,\n" % (CUR, CUR, CUR))
before = month_entries(c1)["total"]
s, _, b = req("POST", "/api/entries/import", {"csv": CSV1, "confirm": False}, c1)
r = jbody(b)
check("预览 200", s == 200 and r.get("ok") is True)
check("预览计数 2 有效 1 错误", r.get("validCount") == 2 and r.get("errorCount") == 1, str(r)[:150])
check("错误行号=4", r["errors"][0]["line"] == 4, str(r.get("errors")))
check("预览含首行明细", r["preview"][0]["merchant"] == "导入商家A" and r["preview"][0]["amount"] == 15.5)
check("预览不入账", month_entries(c1)["total"] == before)
s, _, b = req("POST", "/api/entries/import", {"csv": CSV1, "confirm": True}, c1)
r = jbody(b)
check("确认导入 2 跳过 1", s == 200 and r.get("imported") == 2 and r.get("skipped") == 1)
d = month_entries(c1)
imp = [e for e in d["entries"] if e["source"] == "import"]
check("入账 source=import", len(imp) == 2)
ia = next(e for e in imp if e["kind"] == "expense")
check("中文标签/报销映射", ia["tags"] == ["午餐", "出差"] and ia["reimburse"] == "pending")
check("中文收入映射", any(e["kind"] == "income" and e["amount"] == 8000 for e in imp))

s, _, b = req("GET", "/api/entries/export?month=" + CUR, cookie=c1)
check("导出 13 列 CSV", s == 200 and b.startswith(b"\xef\xbb\xbf"))
s, _, b = req("POST", "/api/entries/import", {"csv": b.decode("utf-8"), "confirm": False}, c1)
r = jbody(b)
check("13 列导出往返可解析（含 BOM）", s == 200 and r.get("validCount") == month_entries(c1)["total"]
      and r.get("errorCount") == 0, str(r)[:150])

s, _, b = req("POST", "/api/entries/import", {"csv": "甲,乙\n1,2\n", "confirm": False}, c1)
check("缺必需表头 400", s == 400 and "表头" in jbody(b).get("error", ""))
s, _, b = req("POST", "/api/entries/import", {"csv": "", "confirm": False}, c1)
check("空 csv 400", s == 400)
s, _, b = req("POST", "/api/entries/import", {"csv": 123, "confirm": False}, c1)
check("csv 非字符串 400", s == 400)
s, _, b = req("POST", "/api/entries/import",
              {"csv": "时间,金额,分类,支付方式\n", "confirm": False}, c1)
check("只有表头 400", s == 400)
big_csv = "时间,金额,分类,支付方式\n" + ("%s-01 12:00,1,餐饮,微信\n" % CUR) * 2001
s, _, b = req("POST", "/api/entries/import", {"csv": big_csv, "confirm": False}, c1)
check("超过 2000 行 400", s == 400 and "2000" in jbody(b).get("error", ""))
s, _, b = req("POST", "/api/entries/import", {"csv": CSV1}, c1, raw=b"x" * (2 * 1024 * 1024 + 1))
check("超过 2MB 413", s == 413)
check("导入未登入 401", req("POST", "/api/entries/import", {"csv": CSV1})[0] == 401)
blank = "时间,金额,分类,支付方式\n\n%s-10 12:00,5,餐饮,现金\n\n" % CUR
s, _, b = req("POST", "/api/entries/import", {"csv": blank, "confirm": True}, c1)
check("空行跳过正常入账", s == 200 and jbody(b).get("imported") == 1)
allbad = "时间,金额,分类,支付方式\n%s-11 12:00,-3,餐饮,微信\n" % CUR
s, _, b = req("POST", "/api/entries/import", {"csv": allbad, "confirm": True}, c1)
check("全错误行 imported=0", s == 200 and jbody(b).get("imported") == 0 and jbody(b).get("skipped") == 1)

# —— 周期记账 ——
RULE = {"kind": "expense", "amount": 88, "category": "居住", "payMethod": "银行卡",
        "dayOfMonth": 1, "merchant": "房东", "tags": ["固定支出"], "note": "每月房租"}
s, _, b = req("POST", "/api/recurring", RULE, c1)
r1 = jbody(b).get("rule", {})
check("创建周期规则", s == 200 and r1.get("dayOfMonth") == 1 and r1.get("active") is True)
for day, label in ((0, "0"), (29, "29"), ("abc", "非整数")):
    bad = dict(RULE); bad["dayOfMonth"] = day
    s, _, b = req("POST", "/api/recurring", bad, c1)
    check("dayOfMonth=%s 400" % label, s == 400)
bad = dict(RULE); bad["amount"] = -1
check("非法金额 400", req("POST", "/api/recurring", bad, c1)[0] == 400)
check("周期未登入 401", req("POST", "/api/recurring", RULE)[0] == 401)
check("列表未登入 401", req("GET", "/api/recurring")[0] == 401)

s, _, b = req("GET", "/api/recurring", cookie=c1)
rules = jbody(b)["rules"]
check("列表含规则且已补生成", s == 200 and any(x["id"] == r1["id"] and x["lastRun"] == CUR for x in rules),
      str(rules)[:150])
d = month_entries(c1)
rec = [e for e in d["entries"] if e["source"] == "recurring"]
check("生成 1 笔 recurring 账", len(rec) == 1 and rec[0]["amount"] == 88
      and rec[0]["spentAt"].startswith(CUR + "-01T09:00") and rec[0]["merchant"] == "房东", str(rec)[:200])
req("GET", "/api/recurring", cookie=c1)
req("GET", "/api/recurring", cookie=c1)
d = month_entries(c1)
check("重复打开不重复生成", len([e for e in d["entries"] if e["source"] == "recurring"]) == 1)

if NOW.day < 28:
    fut = dict(RULE); fut["dayOfMonth"] = NOW.day + 1; fut["note"] = "未到日"
    s, _, b = req("POST", "/api/recurring", fut, c1)
    rf = jbody(b)["rule"]
    req("GET", "/api/recurring", cookie=c1)
    d = month_entries(c1)
    check("未到日不生成", len([e for e in d["entries"] if e["source"] == "recurring"]) == 1)
    s, _, b = req("PUT", "/api/recurring/%d" % rf["id"], {"active": False}, c1)
    check("暂停规则", s == 200 and jbody(b)["rule"]["active"] is False)
    s, _, b = req("PUT", "/api/recurring/%d" % rf["id"], {"active": "yes"}, c1)
    check("非法 active 400", s == 400)
    s, _, b = req("DELETE", "/api/recurring/%d" % rf["id"], cookie=c1)
    check("删除未来日规则", s == 200)

# 暂停的规则即使到期也不生成；恢复后补生成
p = dict(RULE); p["note"] = "暂停测试"; p["amount"] = 66
s, _, b = req("POST", "/api/recurring", p, c1)
rp = jbody(b)["rule"]
req("PUT", "/api/recurring/%d" % rp["id"], {"active": False}, c1)
req("GET", "/api/recurring", cookie=c1)
d = month_entries(c1)
check("暂停不生成", len([e for e in d["entries"] if e["source"] == "recurring"]) == 1)
s, _, b = req("PUT", "/api/recurring/%d" % rp["id"], {"active": True}, c1)
check("恢复规则", s == 200 and jbody(b)["rule"]["active"] is True)
req("GET", "/api/recurring", cookie=c1)
d = month_entries(c1)
rec = [e for e in d["entries"] if e["source"] == "recurring"]
check("恢复后补生成", len(rec) == 2 and any(e["amount"] == 66 for e in rec))

upd = dict(RULE); upd["amount"] = 99; upd["dayOfMonth"] = 2; upd["category"] = "通讯"
s, _, b = req("PUT", "/api/recurring/%d" % r1["id"], upd, c1)
rr = jbody(b).get("rule", {})
check("整条编辑规则", s == 200 and rr.get("amount") == 99 and rr.get("dayOfMonth") == 2
      and rr.get("category") == "通讯")
check("编辑不存在的规则 404", req("PUT", "/api/recurring/99999999", upd, c1)[0] == 404)
check("PUT 未登入 401", req("PUT", "/api/recurring/%d" % r1["id"], upd)[0] == 401)
check("DELETE 未登入 401", req("DELETE", "/api/recurring/%d" % r1["id"])[0] == 401)
s, _, b = req("GET", "/api/recurring", cookie=c2)
check("U2 看不到 U1 规则（隔离）", s == 200 and jbody(b)["rules"] == [])
check("U2 改 U1 规则 404", req("PUT", "/api/recurring/%d" % r1["id"], {"active": False}, c2)[0] == 404)
check("U2 删 U1 规则 404", req("DELETE", "/api/recurring/%d" % r1["id"], cookie=c2)[0] == 404)
s, _, b = req("DELETE", "/api/recurring/%d" % r1["id"], cookie=c1)
check("删除规则", s == 200)
check("重复删除 404", req("DELETE", "/api/recurring/%d" % r1["id"], cookie=c1)[0] == 404)
d = month_entries(c1)
check("删规则不影响已生成账目", len([e for e in d["entries"] if e["source"] == "recurring"]) == 2)

# —— 前端 ——
s, _, b = req("GET", "/recurring", cookie=c1)
check("周期页 200", s == 200 and b"ruleForm" in b and b"ruleList" in b and b"dayOfMonth" in b)
check("周期页未登入跳转", req("GET", "/recurring", follow=False)[0] in (302, 303))
s, _, b = req("GET", "/static/recurring.js")
check("recurring.js 暂停/恢复/编辑", b"data-toggle" in b and b"data-edit" in b and b"/api/recurring/" in b)
s, _, b = req("GET", "/ledger", cookie=c1)
check("流水页批量+导入控件", s == 200 and b"bulkBar" in b and b"bulkEditPanel" in b
      and b"importFile" in b and b"importConfirmBtn" in b and b"import/template" in b)
s, _, b = req("GET", "/static/ledger.js")
check("ledger.js 批量/导入逻辑", b"/api/entries/bulk" in b and b"/api/entries/import" in b
      and b"data-sel" in b and b"FileReader" in b and b'colspan="6"' in b)
s, _, b = req("GET", "/static/style.css")
check("CSS 批量/导入样式", b".bulk-bar" in b and b".bulk-edit" in b and b".import-errors" in b)
s, _, b = req("GET", "/", cookie=c1)
check("首页周期/批量入口", s == 200 and "/recurring".encode() in b
      and "周期记账".encode() in b and "批量与导入".encode() in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)