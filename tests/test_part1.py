# -*- coding: utf-8 -*-
"""第一部分回归：登入注册 / 个人信息 / 安全防护。
直连 127.0.0.1:8799。注意：爆破锁定测试会锁 127.0.0.1，跑完须重启服务清计数。
"""
import json
import sys
import time
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8799"
PASSED = []
FAILED = []


def req(method, path, body=None, cookie=None, headers=None):
    r = urllib.request.Request(BASE + path, method=method)
    r.add_header("Content-Type", "application/json")
    if cookie:
        r.add_header("Cookie", cookie)
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    data = json.dumps(body).encode() if body is not None else None
    try:
        resp = urllib.request.urlopen(r, data, timeout=15)
        return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def req_nr(method, path, headers=None):
    opener = urllib.request.build_opener(NoRedirect)
    r = urllib.request.Request(BASE + path, method=method)
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        resp = opener.open(r, timeout=15)
        return resp.status, dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers)


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("  " + detail if detail and not cond else ""))


def jbody(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


def session_cookie(headers):
    sc = headers.get("Set-Cookie", "")
    return sc.split(";")[0] if sc else ""


suffix = str(int(time.time()))[-6:]
U1 = "t_u" + suffix
U2 = "t_v" + suffix
P1 = "pass1234abcd"
P2 = "pass5678efgh"

# 1. health
s, h, b = req("GET", "/api/health")
check("health 200", s == 200 and jbody(b).get("service") == "ledger")

# 2. 未登入访问保护接口
s, _, b = req("GET", "/api/auth/me")
check("未登入 me 401", s == 401)
s, _, b = req("GET", "/api/profile")
check("未登入 profile 401", s == 401)

# 3. 注册校验
s, _, b = req("POST", "/api/auth/register", {"username": "x", "password": P1})
check("短用户名 400", s == 400)
s, _, b = req("POST", "/api/auth/register", {"username": U1, "password": "short"})
check("短密码 400", s == 400)

# 4. 正常注册（带会话 Cookie）
s, h, b = req("POST", "/api/auth/register", {"username": U1, "password": P1, "nickname": "测试员"})
c1 = session_cookie(h)
check("注册 200+会话", s == 200 and "ledger_session=" in c1, str(s) + " " + b.decode("utf-8", "replace"))
check("会话 HttpOnly", "HttpOnly" in h.get("Set-Cookie", ""))
check("会话 SameSite=Lax", "SameSite=Lax" in h.get("Set-Cookie", ""))

# 5. 重复注册 409（等冷却避免 429 干扰：先等待）
time.sleep(10.5)
s, _, b = req("POST", "/api/auth/register", {"username": U1, "password": P1})
check("重复注册 409", s == 409)

# 6. 第二个用户（验证隔离）
s, h, b = req("POST", "/api/auth/register", {"username": U2, "password": P2})
c2 = session_cookie(h)
check("第二用户注册 200", s == 200 and bool(c2))

# 7. me / profile
s, _, b = req("GET", "/api/auth/me", cookie=c1)
d = jbody(b)
check("me 返回本人", s == 200 and d.get("username") == U1 and d.get("nickname") == "测试员")
check("默认币种 CNY", d.get("currency") == "CNY")
check("默认无上限", d.get("monthlyLimit") is None)

# 8. 更新个人信息
s, _, b = req("POST", "/api/profile", {"nickname": "记账达人", "email": "t@example.com",
                                      "currency": "USD", "monthlyLimit": 3000}, cookie=c1)
d = jbody(b)
check("保存资料 200", s == 200 and d.get("nickname") == "记账达人" and d.get("currency") == "USD"
      and d.get("monthlyLimit") == 3000 and d.get("email") == "t@example.com")

# 9. 资料校验
s, _, b = req("POST", "/api/profile", {"nickname": "", "currency": "CNY"}, cookie=c1)
check("空昵称 400", s == 400)
s, _, b = req("POST", "/api/profile", {"nickname": "n", "email": "bad-email", "currency": "CNY"}, cookie=c1)
check("坏邮箱 400", s == 400)
s, _, b = req("POST", "/api/profile", {"nickname": "n", "currency": "XXX"}, cookie=c1)
check("坏币种 400", s == 400)
s, _, b = req("POST", "/api/profile", {"nickname": "n", "currency": "CNY", "monthlyLimit": -5}, cookie=c1)
check("负上限 400", s == 400)

# 10. 用户隔离：c2 读不到 U1 资料
s, _, b = req("GET", "/api/profile", cookie=c2)
check("用户隔离", s == 200 and jbody(b).get("username") == U2 and jbody(b).get("nickname") == U2)

# 11. 登出后 Cookie 失效（客户端清除；服务端 HMAC 无状态，验证前端契约 Max-Age=0）
s, h, b = req("POST", "/api/auth/logout", cookie=c2)
check("登出 200+清 Cookie", s == 200 and "Max-Age=0" in h.get("Set-Cookie", ""))

# 12. 错误密码 401
s, _, b = req("POST", "/api/auth/login", {"username": U1, "password": "wrongpass123"})
check("错密码 401", s == 401)

# 13. 正确登入
s, h, b = req("POST", "/api/auth/login", {"username": U1, "password": P1})
c1b = session_cookie(h)
check("登入 200+会话", s == 200 and bool(c1b))

# 14. 改密：旧密码错 401；成功后旧会话全失效
s, _, b = req("POST", "/api/auth/password", {"oldPassword": "wrongpass123", "newPassword": "newpass1234"}, cookie=c1b)
check("改密旧密码错 401", s == 401)
s, h, b = req("POST", "/api/auth/password", {"oldPassword": P1, "newPassword": "newpass1234"}, cookie=c1b)
check("改密 200", s == 200)
s, _, b = req("GET", "/api/auth/me", cookie=c1b)
check("改密后旧会话失效", s == 401)
s, _, b = req("GET", "/api/auth/me", cookie=c1)
check("改密后更早会话也失效", s == 401)
s, h, b = req("POST", "/api/auth/login", {"username": U1, "password": "newpass1234"})
check("新密码可登入", s == 200)

# 15. 页面路由
s, h, b = req("GET", "/")
check("未登入首页=登入页", s == 200 and "欢迎使用智能记账" in b.decode("utf-8"))
s, h, b = req("POST", "/api/auth/login", {"username": U1, "password": "newpass1234"})
c1c = session_cookie(h)
s, h, b = req("GET", "/", cookie=c1c)
check("已登入首页=功能页", s == 200 and "记一笔" in b.decode("utf-8"))
s, h, b = req("GET", "/profile", cookie=c1c)
check("个人信息页 200", s == 200 and "修改密码" in b.decode("utf-8"))
s, h = req_nr("GET", "/profile")
check("未登入 /profile 302", s == 302 and h.get("Location") == "/")

# 16. 静态资源与指纹缓存
s, h, b = req("GET", "/static/style.css")
check("css 200", s == 200)
s, h, b = req("GET", "/")
ver = None
import re as _re
m = _re.search(r"style\.css\?v=([0-9a-f]{12})", b.decode("utf-8"))
if m:
    ver = m.group(1)
s, h, b = req("GET", "/static/style.css?v=" + (ver or ""))
check("指纹长缓存", s == 200 and "immutable" in h.get("Cache-Control", ""))

# 17. 路径穿越防护
s, _, b = req("GET", "/static/../server.py")
check("路径穿越 404", s == 404)

# 18. http→308 强制 HTTPS（模拟隧道头）
s, h = req_nr("GET", "/", headers={"Host": "ledger.zzurvanaes.info", "X-Forwarded-Proto": "http"})
check("http 308 → https", s == 308 and h.get("Location") == "https://ledger.zzurvanaes.info/")
s, h, b = req("GET", "/api/health", headers={"Host": "ledger.zzurvanaes.info", "X-Forwarded-Proto": "https"})
check("https HSTS", "max-age=31536000" in h.get("Strict-Transport-Security", ""))
check("CSP 存在", "default-src 'self'" in (req("GET", "/")[1].get("Content-Security-Policy", "")))

# 19. 爆破锁定（放最后：会锁 127.0.0.1 15 分钟，跑完须重启服务）
locked = False
for i in range(10):
    s, _, b = req("POST", "/api/auth/login", {"username": U1, "password": "badbadbad123"})
    if s == 429:
        locked = True
        break
check("连错 8 次锁 429", locked)
s, _, b = req("POST", "/api/auth/login", {"username": U1, "password": "newpass1234"})
check("锁定期间正确密码也拒", s == 429)

print("\n%d/%d passed" % (len(PASSED), len(PASSED) + len(FAILED)))
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)