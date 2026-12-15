# -*- coding: utf-8 -*-
"""第八轮第一部分回归：多色彩识别（分类专属色/20色板自动分配/profile 配色覆盖/meta 色彩映射）。
须对测试实例运行：LEDGER_PORT=8899 LEDGER_AI_MOCK=1 LEDGER_DATA_DIR=tests\\testdata
"""
import json
import re
import sys
import time
import urllib.request
import urllib.error
from urllib.parse import quote

BASE = "http://127.0.0.1:8899"
PASSED = []
FAILED = []
COLOR_RE = re.compile(r"^#[0-9a-f]{6}$")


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


def profile_post(cookie, colors="__omit__", nickname="色彩测试"):
    body = {"nickname": nickname, "email": "", "currency": "CNY", "monthlyLimit": None}
    if colors != "__omit__":
        body["categoryColors"] = colors
    return req("POST", "/api/profile", body, cookie=cookie)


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

# —— 默认分类配色 ——
s, _, b = req("GET", "/api/meta", cookie=c1)
m = jbody(b)
check("meta 200 含 categoryColors", s == 200 and isinstance(m.get("categoryColors"), dict))
cc = m.get("categoryColors", {})
defaults = ["餐饮", "交通", "购物", "居住", "娱乐", "医疗", "教育", "通讯", "人情", "其他"]
check("10 默认分类全部有颜色", all(c in cc for c in defaults), str(cc))
check("颜色均为 #rrggbb", all(COLOR_RE.match(v) for v in cc.values()), str(cc))
check("默认分类颜色互不相同", len(set(cc[c] for c in defaults)) == 10)
check("餐饮固定红 #e05d5d", cc.get("餐饮") == "#e05d5d")
s, _, b = req("GET", "/api/profile", cookie=c1)
check("新账号配色覆盖为空", jbody(b).get("categoryColors") == {})

# —— 自定义分类自动分配 ——
now = time.strftime("%Y-%m-%dT12:00")
for cat in ("宠物", "旅行"):
    s, _, b = req("POST", "/api/entries", {"amount": 10, "category": cat, "payMethod": "微信",
                                           "spentAt": now, "note": "t"}, cookie=c1)
    check("记账自定义分类 " + cat, s == 200)
s, _, b = req("GET", "/api/meta", cookie=c1)
cc2 = jbody(b).get("categoryColors", {})
check("自定义分类进入色表", "宠物" in cc2 and "旅行" in cc2)
check("宠物取色板第 11 色", cc2.get("宠物") == "#16a34a", str(cc2.get("宠物")))
check("旅行取色板第 12 色", cc2.get("旅行") == "#0ea5e9", str(cc2.get("旅行")))
check("自定义色不与默认色重复", cc2.get("宠物") not in [cc[c] for c in defaults])
s, _, b = req("GET", "/api/meta", cookie=c1)
check("分配结果稳定（两次一致）", jbody(b).get("categoryColors") == cc2)

# —— profile 配色覆盖 ——
s, _, b = profile_post(c1, {"餐饮": "#123456"})
check("保存配色覆盖 200", s == 200 and jbody(b).get("categoryColors") == {"餐饮": "#123456"})
s, _, b = req("GET", "/api/meta", cookie=c1)
cc3 = jbody(b).get("categoryColors", {})
check("meta 餐饮已覆盖", cc3.get("餐饮") == "#123456")
check("其余默认色不受影响", cc3.get("交通") == cc.get("交通"))
s, _, b = profile_post(c1, {"餐饮": "#123456", "宠物": "#abcdef", "未来分类": "#010203"})
check("覆盖自定义与未使用分类 200", s == 200)
s, _, b = req("GET", "/api/meta", cookie=c1)
cc4 = jbody(b).get("categoryColors", {})
check("宠物覆盖生效", cc4.get("宠物") == "#abcdef")
check("未使用分类预设色返回", cc4.get("未来分类") == "#010203")
s, _, b = profile_post(c1, nickname="改名不改色")
check("不传 categoryColors 保留覆盖", s == 200 and jbody(b).get("categoryColors", {}).get("餐饮") == "#123456")
s, _, b = profile_post(c1, {})
check("传空对象清空覆盖", s == 200 and jbody(b).get("categoryColors") == {})
s, _, b = req("GET", "/api/meta", cookie=c1)
check("清空后回落默认色", jbody(b).get("categoryColors", {}).get("餐饮") == "#e05d5d")
s, _, b = profile_post(c1, {"餐饮": "#ABCDEF"})
check("大写颜色接受并转小写", s == 200 and jbody(b).get("categoryColors") == {"餐饮": "#abcdef"})

# —— 非法配色 ——
for name, colors in (
    ("非对象", ["#123456"]),
    ("颜色词", {"餐饮": "red"}),
    ("5 位hex", {"餐饮": "#12345"}),
    ("非法hex字符", {"餐饮": "#12345g"}),
    ("分类名超长", {"一二三四五六七八九十甲乙丙": "#123456"}),
    ("空分类名", {"": "#123456"}),
    ("颜色非字符串", {"餐饮": 123456}),
    ("超过50个", {("类%02d" % i): "#123456" for i in range(51)}),
):
    s, _, b = profile_post(c1, colors)
    check("非法配色 400：" + name, s == 400, "got %d" % s)

# —— 隔离 / 未登入 ——
s, _, b = req("GET", "/api/meta", cookie=c2)
check("U2 不受 U1 覆盖影响", jbody(b).get("categoryColors", {}).get("餐饮") == "#e05d5d")
s, _, b = req("GET", "/api/profile", cookie=c2)
check("U2 覆盖为空", jbody(b).get("categoryColors") == {})
s, _, b = req("GET", "/api/meta")
check("未登入 meta 401", s == 401)

# —— 前端 ——
s, _, b = req("GET", "/", cookie=c1)
check("首页引入 colors.js", s == 200 and b"colors.js" in b)
s, _, b = req("GET", "/profile", cookie=c1)
check("个人信息页含配色区", s == 200 and b"colorGrid" in b and b"colorSec" in b)
s, _, b = req("GET", "/static/colors.js")
check("colors.js 含色板/标签色/主题", s == 200 and b"PALETTE" in b and b"tagColor" in b and b"applyTheme" in b)
s, _, b = req("GET", "/static/style.css")
check("样式含色点与配色网格", b".cat-dot" in b and b".color-grid" in b)
s, _, b = req("GET", "/static/home.js")
check("home.js 色点渲染", b"catDot" in b and b"setCategories" in b)
s, _, b = req("GET", "/static/ledger.js")
check("ledger.js 彩色标签", b"tagChip" in b and b"catDot" in b)
s, _, b = req("GET", "/static/reports.js")
check("reports.js 色彩映射", b"setCategories" in b and b"catDot" in b)
s, _, b = req("GET", "/static/profile.js")
check("profile.js 配色收集", b"collectColors" in b and b"renderColorGrid" in b)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)