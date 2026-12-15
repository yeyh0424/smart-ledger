# -*- coding: utf-8 -*-
"""智能记账站 — 本地记账网站（标准库实现，零第三方依赖）
port 8799，仅绑 127.0.0.1，外网经 Cloudflare 命名隧道 ledger.zzurvanaes.info。
第一部分：登入注册 + 个人信息。后续：记账核心 / 票据识别 / 月结算 / 上限提醒。
"""
import base64
import csv
import gzip
import hashlib
import hmac
import io
import json
import math
import os
import queue
import re
import secrets
import sqlite3
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
DATA = os.environ.get("LEDGER_DATA_DIR") or os.path.join(BASE, "data")
LOGS = os.path.join(BASE, "logs")
DB_PATH = os.path.join(DATA, "ledger.db")
PORT = int(os.environ.get("LEDGER_PORT", "8799"))
PUBLIC_ORIGIN = os.environ.get("LEDGER_PUBLIC_ORIGIN", "https://ledger.zzurvanaes.info")
BJT = timezone(timedelta(hours=8))

_db_lock = threading.Lock()
SESSION_TTL = 7 * 86400      # 账号会话 7 天
SESSION_COOKIE = "ledger_session"
MAX_FAILS = 8                # 同 IP 连错 8 次锁 15 分钟
LOCK_SECS = 900
LOGIN_FAIL_DELAY = 0.4       # 失败响应延迟，拖慢爆破
_auth_fails = {}             # ip -> [count, window_start]
_last_register = {}          # ip -> monotonic
REGISTER_COOLDOWN = 10.0
SESSION_SECRET = None        # main() 初始化，持久化于 data/session-secret.key
ASSET_VER = None             # 静态文件指纹，HTML 注入 ?v= 实现长缓存
LOG_KEEP_DAYS = 30

CURRENCIES = {"CNY": "¥ 人民币", "USD": "$ 美元", "EUR": "€ 欧元", "JPY": "JP¥ 日元",
              "GBP": "£ 英镑", "HKD": "HK$ 港币", "TWD": "NT$ 新台币"}
CATEGORIES = ["餐饮", "交通", "购物", "居住", "娱乐", "医疗", "教育", "通讯", "人情", "其他"]
PAY_METHODS = ["现金", "银行卡", "信用卡", "微信", "支付宝", "云闪付", "其他"]
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# —— 第七轮第一部分：账单详细化 ——
KINDS = ("expense", "income")            # 支出 / 收入
REIMBURSE_STATES = ("none", "pending", "done")   # 无需报销 / 待报销 / 已报销
MAX_TAGS = 5
MAX_MERCHANT_LEN = 40

# —— 第七轮第二部分：流水页高级筛选 + CSV 导出 ——
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_RANGE_DAYS = 366
MAX_EXPORT_ROWS = 10000
KIND_CN = {"expense": "支出", "income": "收入"}
REIMB_CN = {"none": "无需报销", "pending": "待报销", "done": "已报销"}

# —— 第八轮第一部分：多色彩识别 ——
PALETTE = ["#e05d5d", "#3b82c4", "#e8873d", "#8a63d2", "#d25fa8",
           "#2fa3a0", "#5b8c3e", "#6f7bd9", "#c9a227", "#8a97a5",
           "#16a34a", "#0ea5e9", "#f59e0b", "#ef4444", "#8b5cf6",
           "#ec4899", "#14b8a6", "#84cc16", "#f97316", "#64748b"]
DEFAULT_CATEGORY_COLORS = dict(zip(CATEGORIES, PALETTE[:len(CATEGORIES)]))
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_COLOR_OVERRIDES = 50

# —— 第八轮第二部分：主题配色 ——
THEMES = ("default", "warm", "forest", "violet", "dark")

# —— 第八轮第三部分：进阶升级功能（批量操作 / CSV 导入 / 周期记账） ——
MAX_BULK_IDS = 200
MAX_IMPORT_ROWS = 2000
MAX_IMPORT_BODY = 2 * 1024 * 1024
RECUR_INTERVAL = int(os.environ.get("LEDGER_RECUR_INTERVAL", "3600"))
# —— 第九轮：分类预算 / 趋势 / 回收站+备份 ——
MAX_CATEGORY_BUDGETS = 50
TRASH_KEEP_DAYS = 30
TRASH_PURGE_INTERVAL = int(os.environ.get("LEDGER_TRASH_PURGE_INTERVAL", "3600"))
MAX_BACKUP_BODY = 8 * 1024 * 1024
MAX_BACKUP_ENTRIES = 5000
MAX_BACKUP_RULES = 100
MAX_TREND_MONTHS = 24
MAX_TREND_CATS = 4
IMPORT_HEADER_ALIASES = {
    "时间": "spentAt", "消费时间": "spentAt",
    "类型": "kind", "金额": "amount",
    "分类": "category", "分类/用途": "category",
    "商家/地点": "merchant", "商家": "merchant",
    "支付方式": "payMethod", "支出方式": "payMethod",
    "标签": "tags", "报销状态": "reimburse", "备注": "note",
}
KIND_BY_CN = {"支出": "expense", "收入": "income"}
REIMB_BY_CN = {v: k for k, v in REIMB_CN.items()}

# —— 第三部分：票据识别 ——
UPLOAD_DIR = os.path.join(DATA, "uploads")
OLLAMA_URL = os.environ.get("LEDGER_OLLAMA", "http://127.0.0.1:11435")
VISION_MODEL = os.environ.get("LEDGER_VISION_MODEL", "qwen2.5vl:7b")
AI_MOCK = os.environ.get("LEDGER_AI_MOCK") == "1"   # 仅测试用
TTS_URL = os.environ.get("LEDGER_TTS", "http://127.0.0.1:8801")  # MOSS 语音服务（本机 WSL）
TTS_COOLDOWN = 5.0           # 同 IP 播报间隔（秒）
_last_tts = {}               # ip -> monotonic
_tts_busy = threading.Lock()  # MOSS 合成串行，占用中直接 429 不排队
_tts_cache = {}              # (uid, month, 统计指纹) -> wav；账目变动自动失效
MAX_FILES = 10
MAX_FILE_SIZE = 8 * 1024 * 1024
MAX_UPLOAD_BODY = 60 * 1024 * 1024
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
TEXT_EXTS = {".txt", ".csv", ".md"}
PDF_EXTS = {".pdf"}
ALLOWED_EXTS = IMAGE_EXTS | TEXT_EXTS | PDF_EXTS
_ai_queue = queue.Queue()
_ollama_probe = [0.0, False]   # [上次探测时间, 是否在线]，10 秒缓存

# —— 第四部分：每月自动结算 ——
SETTLE_INTERVAL = int(os.environ.get("LEDGER_SETTLE_INTERVAL", "3600"))  # 自动结算巡检间隔（秒）

EXTRACT_PROMPT = (
    "你是票据识别助手。请从这张票据图片或文本中提取消费信息，只输出一个 JSON 对象，不要输出其他内容：\n"
    '{"amount": 实付总金额数字或null, "category": "消费分类（餐饮/交通/购物/居住/娱乐/医疗/教育/通讯/人情/其他 之一，或不超过12字的自定义短词）", '
    '"payMethod": "支付方式（现金/银行卡/信用卡/微信/支付宝/云闪付/其他 之一）", '
    '"spentAt": "消费时间 YYYY-MM-DDTHH:MM 格式，无法确定填null", '
    '"note": "商家与用途简述，不超过50字"}\n'
    "金额取实际支付总额（优先实付/合计，不是原价）；无法确定的字段填 null。"
)
USERNAME_RE = re.compile(r"^[A-Za-z0-9_一-鿿]{2,20}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")

# 控制字符与双向覆盖字符（防昵称视觉欺骗）
_BAD_CHARS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069]")


def clean_text(s):
    s = _BAD_CHARS.sub("", s)
    return s.replace("\n", " ").replace("\r", " ").replace("\t", " ").strip()


def compute_asset_ver():
    h = hashlib.md5()
    for name in sorted(os.listdir(STATIC)):
        p = os.path.join(STATIC, name)
        if os.path.isfile(p):
            st = os.stat(p)
            h.update(("%s|%d|%d" % (name, st.st_size, st.st_mtime_ns)).encode())
    return h.hexdigest()[:12]


def prune_rate_tables():
    """限流/锁定表定期清理，防长期运行内存增长。"""
    while True:
        time.sleep(600)
        now = time.monotonic()
        for ip in [k for k, v in _last_register.items() if now - v > REGISTER_COOLDOWN * 4]:
            _last_register.pop(ip, None)
        for ip in [k for k, v in _last_tts.items() if now - v > TTS_COOLDOWN * 4]:
            _last_tts.pop(ip, None)
        wt = time.time()
        for ip in [k for k, v in _auth_fails.items() if wt - v[1] > LOCK_SECS * 2]:
            _auth_fails.pop(ip, None)


def prune_old_logs():
    cutoff = time.time() - LOG_KEEP_DAYS * 86400
    try:
        for name in os.listdir(LOGS):
            p = os.path.join(LOGS, name)
            if name.startswith("access-") and os.path.getmtime(p) < cutoff:
                os.remove(p)
    except OSError:
        pass


def load_session_secret():
    path = os.path.join(DATA, "session-secret.key")
    if not os.path.isfile(path):
        with open(path, "w", encoding="ascii") as f:
            f.write(secrets.token_hex(32))
    with open(path, encoding="ascii") as f:
        return f.read().strip()


def hash_key(key, salt=None):
    salt = salt or secrets.token_hex(8)
    dk = hashlib.pbkdf2_hmac("sha256", key.encode("utf-8"), bytes.fromhex(salt), 100_000)
    return salt + "$" + dk.hex()


def verify_key(stored, key):
    if not stored:
        return False
    salt, _ = stored.split("$", 1)
    return secrets.compare_digest(stored, hash_key(key, salt))


def make_session(uid):
    with _db_lock, db() as conn:
        row = conn.execute("SELECT token_epoch FROM users WHERE id=?", (uid,)).fetchone()
    epoch = row["token_epoch"] if row else 0
    exp = int(time.time()) + SESSION_TTL
    sig = hmac.new(SESSION_SECRET.encode(), ("u|%d|%d|%d" % (uid, exp, epoch)).encode(), hashlib.sha256).hexdigest()
    return "%d.%d.%s" % (uid, exp, sig)


def check_session(value):
    try:
        uid_s, exp_s, sig = value.split(".", 2)
        uid, exp = int(uid_s), int(exp_s)
    except (ValueError, AttributeError):
        return None
    if exp < time.time():
        return None
    with _db_lock, db() as conn:
        row = conn.execute("SELECT token_epoch FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return None
    expect = hmac.new(SESSION_SECRET.encode(), ("u|%d|%d|%d" % (uid, exp, row["token_epoch"])).encode(), hashlib.sha256).hexdigest()
    return uid if hmac.compare_digest(expect, sig) else None


@contextmanager
def db():
    # 连接必须关闭：sqlite3.Connection 的 with 只提交/回滚不 close（沿用 tree 站教训）
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db():
    os.makedirs(DATA, exist_ok=True)
    with _db_lock, db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                nickname TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                pass_hash TEXT NOT NULL,
                token_epoch INTEGER NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT 'CNY',
                monthly_limit REAL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                pay_method TEXT NOT NULL,
                spent_at TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'expense',
                merchant TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                reimburse TEXT NOT NULL DEFAULT 'none',
                upload_id INTEGER REFERENCES uploads(id),
                updated_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_entries_user_month ON entries(user_id, spent_at);
            CREATE TABLE IF NOT EXISTS uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                filename TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                mime TEXT NOT NULL,
                size INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                error TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                upload_id INTEGER NOT NULL REFERENCES uploads(id),
                amount REAL,
                category TEXT,
                pay_method TEXT,
                spent_at TEXT,
                note TEXT,
                raw TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_uploads_user ON uploads(user_id);
            CREATE INDEX IF NOT EXISTS idx_drafts_user_status ON drafts(user_id, status);
            CREATE TABLE IF NOT EXISTS settlements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                month TEXT NOT NULL,
                total REAL NOT NULL,
                count INTEGER NOT NULL,
                report TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, month)
            );
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                month TEXT NOT NULL,
                level TEXT NOT NULL,
                percent REAL NOT NULL,
                total REAL NOT NULL,
                monthly_limit REAL NOT NULL,
                acked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, month, level)
            );
            CREATE TABLE IF NOT EXISTS recurring (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                kind TEXT NOT NULL DEFAULT 'expense',
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                pay_method TEXT NOT NULL,
                merchant TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                reimburse TEXT NOT NULL DEFAULT 'none',
                note TEXT NOT NULL DEFAULT '',
                day_of_month INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                last_run TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_recurring_user ON recurring(user_id);
            CREATE TABLE IF NOT EXISTS cat_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                month TEXT NOT NULL,
                category TEXT NOT NULL,
                percent REAL NOT NULL,
                total REAL NOT NULL,
                budget REAL NOT NULL,
                acked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, month, category)
            );
            """
        )
        # 第七轮平滑迁移：老库 entries 补详细化字段（新库建表已含，幂等）
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(entries)").fetchall()}
        for col, ddl in (
            ("kind", "TEXT NOT NULL DEFAULT 'expense'"),
            ("merchant", "TEXT NOT NULL DEFAULT ''"),
            ("tags", "TEXT NOT NULL DEFAULT '[]'"),
            ("reimburse", "TEXT NOT NULL DEFAULT 'none'"),
            ("upload_id", "INTEGER REFERENCES uploads(id)"),
            ("updated_at", "TEXT"),
            ("deleted_at", "TEXT"),
        ):
            if col not in cols:
                conn.execute("ALTER TABLE entries ADD COLUMN %s %s" % (col, ddl))
        conn.execute("CREATE INDEX IF NOT EXISTS idx_entries_trash ON entries(deleted_at)")
        # 第八轮平滑迁移：users 补分类配色与主题（幂等）
        ucols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "category_colors" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN category_colors TEXT NOT NULL DEFAULT '{}'")
        if "theme" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN theme TEXT NOT NULL DEFAULT 'default'")
        # 第九轮平滑迁移：users 补分类预算（幂等）
        if "category_budgets" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN category_budgets TEXT NOT NULL DEFAULT '{}'")


def register_user(username, password, nickname):
    with _db_lock, db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            return None, "该用户名已被注册，换一个或直接登入", 409
        now = datetime.now(BJT).isoformat()
        cur = conn.execute(
            "INSERT INTO users (username,nickname,pass_hash,created_at) VALUES (?,?,?,?)",
            (username, nickname or username, hash_key(password), now),
        )
        uid = cur.lastrowid
    return {"uid": uid, "username": username}, None, 200


def login_user(username, password, ip):
    rec = _auth_fails.get(ip)
    now = time.time()
    if rec and rec[0] >= MAX_FAILS:
        if now - rec[1] < LOCK_SECS:
            return None, "尝试次数过多，请 15 分钟后再试", 429
        _auth_fails.pop(ip, None)
    with _db_lock, db() as conn:
        row = conn.execute("SELECT id,username,pass_hash FROM users WHERE username=?", (username,)).fetchone()
    if not row or not verify_key(row["pass_hash"], password):
        time.sleep(LOGIN_FAIL_DELAY)
        rec = _auth_fails.setdefault(ip, [0, time.time()])
        rec[0] += 1
        return None, "用户名或密码错误", 401
    _auth_fails.pop(ip, None)
    return {"uid": row["id"], "username": row["username"]}, None, 200


def change_password(uid, old, new, ip):
    if not 8 <= len(new) <= 64:
        return None, "新密码需为 8–64 位", 400
    rec = _auth_fails.get(ip)
    now = time.time()
    if rec and rec[0] >= MAX_FAILS and now - rec[1] < LOCK_SECS:
        return None, "尝试次数过多，请 15 分钟后再试", 429
    with _db_lock, db() as conn:
        row = conn.execute("SELECT pass_hash FROM users WHERE id=?", (uid,)).fetchone()
        if not row:
            return None, "账号不存在", 401
        if not verify_key(row["pass_hash"], old):
            time.sleep(LOGIN_FAIL_DELAY)
            rec = _auth_fails.setdefault(ip, [0, time.time()])
            rec[0] += 1
            return None, "旧密码不正确", 401
        conn.execute(
            "UPDATE users SET pass_hash=?, token_epoch=token_epoch+1 WHERE id=?",
            (hash_key(new), uid),
        )
    _auth_fails.pop(ip, None)
    return {"ok": True}, None, 200


def get_profile(uid):
    with _db_lock, db() as conn:
        u = conn.execute(
            "SELECT username,nickname,email,currency,monthly_limit,created_at,category_colors,theme,category_budgets FROM users WHERE id=?",
            (uid,),
        ).fetchone()
    if not u:
        return None
    return {
        "username": u["username"],
        "nickname": u["nickname"],
        "email": u["email"],
        "currency": u["currency"],
        "monthlyLimit": u["monthly_limit"],
        "createdAt": u["created_at"],
        "categoryColors": json.loads(u["category_colors"] or "{}"),
        "theme": u["theme"] or "default",
        "categoryBudgets": json.loads(u["category_budgets"] or "{}"),
    }


def update_profile(uid, payload):
    nickname = clean_text(str(payload.get("nickname") or ""))
    email = clean_text(str(payload.get("email") or ""))
    currency = str(payload.get("currency") or "CNY")
    limit_raw = payload.get("monthlyLimit")
    if not 1 <= len(nickname) <= 16:
        return None, "昵称需为 1–16 个字符", 400
    if email and (len(email) > 254 or not EMAIL_RE.match(email)):
        return None, "邮箱格式不正确", 400
    if currency not in CURRENCIES:
        return None, "请选择有效的币种", 400
    limit = None
    if limit_raw not in (None, "", 0, "0"):
        try:
            limit = float(limit_raw)
        except (TypeError, ValueError):
            return None, "月支出上限须为数字", 400
        if not 0 < limit <= 1e9:
            return None, "月支出上限须在 0–10 亿之间（留空表示不设上限）", 400
    # 第八轮①：分类配色覆盖（不传则保留原值）
    colors_json = None
    if "categoryColors" in payload:
        raw_colors = payload.get("categoryColors")
        if not isinstance(raw_colors, dict):
            return None, "分类配色须为对象", 400
        if len(raw_colors) > MAX_COLOR_OVERRIDES:
            return None, "最多自定义 50 个分类的颜色", 400
        cleaned = {}
        for k, v in raw_colors.items():
            k = clean_text(str(k))
            if not 1 <= len(k) <= 12:
                return None, "配色分类名需为 1–12 个字符", 400
            if not isinstance(v, str) or not COLOR_RE.match(v):
                return None, "颜色须为 #RRGGBB 格式", 400
            cleaned[k] = v.lower()
        colors_json = json.dumps(cleaned, ensure_ascii=False)
    # 第八轮②：主题（不传则保留原值）
    theme = None
    if "theme" in payload:
        theme = str(payload.get("theme") or "default")
        if theme not in THEMES:
            return None, "无效的主题", 400
    # 第九轮①：分类预算（不传则保留原值；值为空/0 表示取消该分类预算）
    budgets_json = None
    if "categoryBudgets" in payload:
        raw_budgets = payload.get("categoryBudgets")
        if not isinstance(raw_budgets, dict):
            return None, "分类预算须为对象", 400
        if len(raw_budgets) > MAX_CATEGORY_BUDGETS:
            return None, "最多设置 50 个分类的预算", 400
        cleaned_b = {}
        for k, v in raw_budgets.items():
            k = clean_text(str(k))
            if not 1 <= len(k) <= 12:
                return None, "预算分类名需为 1–12 个字符", 400
            if v in (None, "", 0, "0"):
                continue   # 取消该分类预算
            try:
                bv = float(v)
            except (TypeError, ValueError):
                return None, "分类预算须为数字", 400
            if not math.isfinite(bv) or not 0 < bv <= 1e9:
                return None, "分类预算须在 0–10 亿之间（留空表示不限）", 400
            cleaned_b[k] = round(bv, 2)
        budgets_json = json.dumps(cleaned_b, ensure_ascii=False)
    with _db_lock, db() as conn:
        sets = "nickname=?, email=?, currency=?, monthly_limit=?"
        args = [nickname, email, currency, limit]
        if colors_json is not None:
            sets += ", category_colors=?"
            args.append(colors_json)
        if theme is not None:
            sets += ", theme=?"
            args.append(theme)
        if budgets_json is not None:
            sets += ", category_budgets=?"
            args.append(budgets_json)
        conn.execute("UPDATE users SET " + sets + " WHERE id=?", args + [uid])
    check_limit(uid, datetime.now(BJT).strftime("%Y-%m"))   # 上限调低可能立即触发提醒
    return get_profile(uid), None, 200


def parse_spent_at(s):
    """接受 datetime-local（YYYY-MM-DDTHH:MM）或完整 ISO；无时区按北京时间。"""
    try:
        dt = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    dt = dt.replace(tzinfo=BJT) if dt.tzinfo is None else dt.astimezone(BJT)
    if not 2000 <= dt.year <= 2100:
        return None
    return dt.isoformat(timespec="seconds")


def _validate_tags(tags_raw):
    """标签列表校验（记账/批量修改共用）。返回 (tags, err)。"""
    if not isinstance(tags_raw, list):
        return None, "标签须为列表"
    tags = []
    for t in tags_raw:
        t = clean_text(str(t))
        if not t:
            continue
        if not 1 <= len(t) <= 12:
            return None, "每个标签需为 1–12 个字符"
        if t not in tags:
            tags.append(t)
    if len(tags) > MAX_TAGS:
        return None, "最多 5 个标签"
    return tags, None


def validate_entry(payload, uid=None):
    try:
        amount = float(payload.get("amount"))
    except (TypeError, ValueError):
        return None, "金额须为数字"
    if not math.isfinite(amount) or not 0 < amount <= 1e9:
        return None, "金额须在 0–10 亿之间"
    category = clean_text(str(payload.get("category") or ""))
    if not 1 <= len(category) <= 12:
        return None, "消费分类需为 1–12 个字符"
    pay = str(payload.get("payMethod") or "")
    if pay not in PAY_METHODS:
        return None, "请选择有效的支出方式"
    spent = parse_spent_at(str(payload.get("spentAt") or ""))
    if not spent:
        return None, "消费时间格式不正确"
    note = clean_text(str(payload.get("note") or ""))
    if len(note) > 200:
        return None, "备注最多 200 个字符"
    kind = str(payload.get("kind") or "expense")
    if kind not in KINDS:
        return None, "类型须为支出或收入"
    merchant = clean_text(str(payload.get("merchant") or ""))
    if len(merchant) > MAX_MERCHANT_LEN:
        return None, "商家/地点最多 40 个字符"
    tags, err = _validate_tags(payload.get("tags") or [])
    if err:
        return None, err
    reimburse = str(payload.get("reimburse") or "none")
    if reimburse not in REIMBURSE_STATES:
        return None, "无效的报销状态"
    upload_id = None
    raw_up = payload.get("uploadId")
    if raw_up not in (None, "", 0, "0"):
        try:
            upload_id = int(raw_up)
        except (TypeError, ValueError):
            return None, "票据编号无效"
        if uid is not None:
            with _db_lock, db() as conn:
                own = conn.execute("SELECT 1 FROM uploads WHERE id=? AND user_id=?",
                                   (upload_id, uid)).fetchone()
            if not own:
                return None, "关联票据不存在"
    return {"amount": round(amount, 2), "category": category, "pay_method": pay,
            "spent_at": spent, "note": note, "kind": kind, "merchant": merchant,
            "tags": json.dumps(tags, ensure_ascii=False), "reimburse": reimburse,
            "upload_id": upload_id}, None


def entry_dict(r):
    keys = r.keys()
    d = {"id": r["id"], "amount": r["amount"], "category": r["category"],
         "payMethod": r["pay_method"], "spentAt": r["spent_at"],
         "note": r["note"], "source": r["source"], "createdAt": r["created_at"],
         "kind": r["kind"], "merchant": r["merchant"],
         "tags": json.loads(r["tags"] or "[]"), "reimburse": r["reimburse"],
         "uploadId": r["upload_id"], "updatedAt": r["updated_at"]}
    if "receipt_name" in keys and r["receipt_name"]:
        d["receipt"] = {
            "filename": r["receipt_name"],
            "isImage": os.path.splitext(r["receipt_stored"] or "")[1].lower() in IMAGE_EXTS,
        }
    return d


ENTRY_SELECT = ("SELECT e.*, u.filename AS receipt_name, u.stored_name AS receipt_stored"
                " FROM entries e LEFT JOIN uploads u ON u.id=e.upload_id")


def create_entry(uid, data, source="manual", upload_id=None):
    now = datetime.now(BJT).isoformat(timespec="seconds")
    upid = upload_id if upload_id is not None else data.get("upload_id")
    with _db_lock, db() as conn:
        cur = conn.execute(
            "INSERT INTO entries (user_id,amount,category,pay_method,spent_at,note,source,created_at,"
            "kind,merchant,tags,reimburse,upload_id,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, data["amount"], data["category"], data["pay_method"],
             data["spent_at"], data["note"], source, now,
             data.get("kind", "expense"), data.get("merchant", ""),
             data.get("tags", "[]"), data.get("reimburse", "none"), upid, now),
        )
        r = conn.execute(ENTRY_SELECT + " WHERE e.id=?", (cur.lastrowid,)).fetchone()
    check_limit(uid, data["spent_at"][:7])
    return entry_dict(r)


def update_entry(uid, eid, data):
    now = datetime.now(BJT).isoformat(timespec="seconds")
    with _db_lock, db() as conn:
        cur = conn.execute(
            "UPDATE entries SET amount=?, category=?, pay_method=?, spent_at=?, note=?,"
            " kind=?, merchant=?, tags=?, reimburse=?, upload_id=COALESCE(?, upload_id), updated_at=?"
            " WHERE id=? AND user_id=? AND deleted_at IS NULL",
            (data["amount"], data["category"], data["pay_method"],
             data["spent_at"], data["note"],
             data.get("kind", "expense"), data.get("merchant", ""),
             data.get("tags", "[]"), data.get("reimburse", "none"),
             data.get("upload_id"), now, eid, uid),
        )
        if cur.rowcount == 0:
            return None
        r = conn.execute(ENTRY_SELECT + " WHERE e.id=?", (eid,)).fetchone()
    check_limit(uid, data["spent_at"][:7])
    return entry_dict(r)


def delete_entry(uid, eid):
    """第九轮③：软删除进回收站（30 天后自动彻底清理），统计即时回落。"""
    now = datetime.now(BJT).isoformat(timespec="seconds")
    with _db_lock, db() as conn:
        r = conn.execute("SELECT spent_at FROM entries WHERE id=? AND user_id=? AND deleted_at IS NULL",
                         (eid, uid)).fetchone()
        cur = conn.execute("UPDATE entries SET deleted_at=? WHERE id=? AND user_id=? AND deleted_at IS NULL",
                           (now, eid, uid))
    if cur.rowcount > 0 and r:
        check_limit(uid, r["spent_at"][:7])   # 删账后占比回落，可能降级/收起提醒
    return cur.rowcount > 0


def _like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_entry_filters(uid, q):
    """解析流水筛选参数，返回 (where, args, range_label, err)。日期区间优先于月份。"""
    where = "e.user_id=? AND e.deleted_at IS NULL"
    args = [uid]
    date_from = (q.get("dateFrom") or [""])[0].strip()
    date_to = (q.get("dateTo") or [""])[0].strip()
    if date_from or date_to:
        if not (DATE_RE.match(date_from) and DATE_RE.match(date_to)):
            return None, None, None, "日期区间须成对提供，格式 YYYY-MM-DD"
        try:
            d1 = datetime.strptime(date_from, "%Y-%m-%d")
            d2 = datetime.strptime(date_to, "%Y-%m-%d")
        except ValueError:
            return None, None, None, "日期不存在"
        if d1 > d2:
            return None, None, None, "起始日期不能晚于结束日期"
        if (d2 - d1).days > MAX_RANGE_DAYS:
            return None, None, None, "日期区间最长一年"
        where += " AND substr(e.spent_at,1,10) BETWEEN ? AND ?"
        args += [date_from, date_to]
        label = date_from + "~" + date_to
    else:
        month = (q.get("month") or [datetime.now(BJT).strftime("%Y-%m")])[0]
        if not MONTH_RE.match(month):
            return None, None, None, "月份格式须为 YYYY-MM"
        where += " AND substr(e.spent_at,1,7)=?"
        args.append(month)
        label = month
    category = clean_text((q.get("category") or [""])[0])
    if category:
        where += " AND e.category=?"
        args.append(category)
    method = (q.get("method") or [""])[0]
    if method:
        if method not in PAY_METHODS:
            return None, None, None, "无效的支出方式"
        where += " AND e.pay_method=?"
        args.append(method)
    kind = (q.get("kind") or [""])[0]
    if kind:
        if kind not in KINDS:
            return None, None, None, "类型须为支出或收入"
        where += " AND e.kind=?"
        args.append(kind)
    reimburse = (q.get("reimburse") or [""])[0]
    if reimburse:
        if reimburse not in REIMBURSE_STATES:
            return None, None, None, "无效的报销状态"
        where += " AND e.reimburse=?"
        args.append(reimburse)
    tag = clean_text((q.get("tag") or [""])[0])
    if tag:
        if len(tag) > 12:
            return None, None, None, "标签最多 12 个字符"
        where += " AND e.tags LIKE ? ESCAPE '\\'"
        args.append('%"' + _like_escape(tag) + '"%')
    kw = clean_text((q.get("q") or [""])[0])
    if kw:
        if len(kw) > 40:
            return None, None, None, "关键词最多 40 个字符"
        pat = "%" + _like_escape(kw) + "%"
        where += (" AND (e.note LIKE ? ESCAPE '\\' OR e.merchant LIKE ? ESCAPE '\\'"
                  " OR e.category LIKE ? ESCAPE '\\' OR e.tags LIKE ? ESCAPE '\\')")
        args += [pat, pat, pat, pat]
    lo = hi = None
    for key, name in (("minAmount", "最小金额"), ("maxAmount", "最大金额")):
        raw = (q.get(key) or [""])[0].strip()
        if raw == "":
            continue
        try:
            v = float(raw)
        except ValueError:
            return None, None, None, name + "须为数字"
        if not math.isfinite(v) or not 0 <= v <= 1e9:
            return None, None, None, name + "须在 0–10 亿之间"
        if key == "minAmount":
            lo = v
        else:
            hi = v
    if lo is not None and hi is not None and lo > hi:
        return None, None, None, "最小金额不能大于最大金额"
    if lo is not None:
        where += " AND e.amount>=?"
        args.append(lo)
    if hi is not None:
        where += " AND e.amount<=?"
        args.append(hi)
    return where, args, label, None


def list_entries(uid, where, args, page, page_size, daily=False):
    with _db_lock, db() as conn:
        agg = conn.execute(
            "SELECT COUNT(*) AS n,"
            " COALESCE(SUM(CASE WHEN e.kind='expense' THEN e.amount ELSE 0 END),0) AS s,"
            " COALESCE(SUM(CASE WHEN e.kind='income' THEN e.amount ELSE 0 END),0) AS i"
            " FROM entries e WHERE " + where, args
        ).fetchone()
        rows = conn.execute(
            ENTRY_SELECT + " WHERE " + where + " ORDER BY e.spent_at DESC, e.id DESC LIMIT ? OFFSET ?",
            args + [page_size, (page - 1) * page_size],
        ).fetchall()
        day_rows = []
        if daily:
            day_rows = conn.execute(
                "SELECT substr(e.spent_at,1,10) AS day,"
                " COALESCE(SUM(CASE WHEN e.kind='expense' THEN e.amount ELSE 0 END),0) AS s,"
                " COALESCE(SUM(CASE WHEN e.kind='income' THEN e.amount ELSE 0 END),0) AS i,"
                " COUNT(*) AS n FROM entries e WHERE " + where +
                " GROUP BY day ORDER BY day DESC", args
            ).fetchall()
    out = {"entries": [entry_dict(r) for r in rows], "total": agg["n"],
           "sum": round(agg["s"], 2), "incomeSum": round(agg["i"], 2),
           "page": page, "pageSize": page_size}
    if daily:
        out["dayTotals"] = [{"date": r["day"], "expense": round(r["s"], 2),
                             "income": round(r["i"], 2), "count": r["n"]} for r in day_rows]
    return out


def export_entries_csv(uid, where, args, label):
    """全量导出筛选结果（上限 MAX_EXPORT_ROWS 行），UTF-8 BOM 供 Excel 直开。"""
    with _db_lock, db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM entries e WHERE " + where, args).fetchone()[0]
        rows = conn.execute(
            ENTRY_SELECT + " WHERE " + where + " ORDER BY e.spent_at DESC, e.id DESC LIMIT ?",
            args + [MAX_EXPORT_ROWS],
        ).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间", "类型", "金额", "分类", "商家/地点", "支付方式", "标签",
                "报销状态", "备注", "来源", "票据文件", "创建时间", "最后修改"])
    for r in rows:
        e = entry_dict(r)
        w.writerow([
            e["spentAt"].replace("T", " "), KIND_CN.get(e["kind"], e["kind"]),
            "%.2f" % e["amount"], e["category"], e["merchant"], e["payMethod"],
            "、".join(e["tags"]), REIMB_CN.get(e["reimburse"], e["reimburse"]),
            e["note"], "票据识别" if e["source"] == "ocr" else "手动记账",
            (e.get("receipt") or {}).get("filename", ""),
            (e["createdAt"] or "").replace("T", " "),
            (e["updatedAt"] or "").replace("T", " "),
        ])
    body = b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")
    return body, n > MAX_EXPORT_ROWS


# —— 第八轮第三部分：批量操作 / CSV 导入 / 周期记账 ——

def bulk_entries(uid, payload):
    """批量删除 / 批量修改分类·标签·报销状态。只作用于本人账目。"""
    action = str(payload.get("action") or "")
    if action not in ("delete", "update"):
        return None, "action 须为 delete 或 update", 400
    ids_raw = payload.get("ids")
    if not isinstance(ids_raw, list) or not ids_raw:
        return None, "ids 须为非空列表", 400
    if len(ids_raw) > MAX_BULK_IDS:
        return None, "一次最多操作 200 条", 400
    ids = []
    for i in ids_raw:
        try:
            v = int(i)
        except (TypeError, ValueError):
            return None, "账目编号无效", 400
        if v not in ids:
            ids.append(v)
    sets, args = [], []
    if action == "update":
        if "category" in payload:
            category = clean_text(str(payload.get("category") or ""))
            if not 1 <= len(category) <= 12:
                return None, "消费分类需为 1–12 个字符", 400
            sets.append("category=?")
            args.append(category)
        if "tags" in payload:
            tags, err = _validate_tags(payload.get("tags") or [])
            if err:
                return None, err, 400
            sets.append("tags=?")
            args.append(json.dumps(tags, ensure_ascii=False))
        if "reimburse" in payload:
            reimburse = str(payload.get("reimburse") or "")
            if reimburse not in REIMBURSE_STATES:
                return None, "无效的报销状态", 400
            sets.append("reimburse=?")
            args.append(reimburse)
        if not sets:
            return None, "请至少提供分类、标签或报销状态之一", 400
        sets.append("updated_at=?")
        args.append(datetime.now(BJT).isoformat(timespec="seconds"))
    marks = ",".join("?" * len(ids))
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT id, substr(spent_at,1,7) AS m FROM entries"
            " WHERE user_id=? AND deleted_at IS NULL AND id IN (%s)" % marks,
            [uid] + ids,
        ).fetchall()
        if not rows:
            return None, "没有符合条件的账目", 404
        found = [r["id"] for r in rows]
        months = {r["m"] for r in rows}
        fmarks = ",".join("?" * len(found))
        if action == "delete":
            now = datetime.now(BJT).isoformat(timespec="seconds")
            conn.execute("UPDATE entries SET deleted_at=? WHERE user_id=? AND deleted_at IS NULL"
                         " AND id IN (%s)" % fmarks, [now, uid] + found)
        else:
            conn.execute("UPDATE entries SET " + ",".join(sets) +
                         " WHERE user_id=? AND deleted_at IS NULL AND id IN (%s)" % fmarks,
                         args + [uid] + found)
    for m in months:
        check_limit(uid, m)   # 批量删/改后同步刷新上限提醒
    return {"affected": len(found)}, None, 200


def parse_import_csv(text):
    """解析导入 CSV（本站导出 13 列或简化模板均可）。返回 (result, err)。"""
    text = text.lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return None, "CSV 为空"
    header = [clean_text(h) for h in rows[0]]
    cols = {}
    for i, h in enumerate(header):
        key = IMPORT_HEADER_ALIASES.get(h)
        if key and key not in cols:
            cols[key] = i
    if any(k not in cols for k in ("spentAt", "amount", "category", "payMethod")):
        return None, "表头缺少必需列：时间/金额/分类/支付方式"
    if len(rows) - 1 > MAX_IMPORT_ROWS:
        return None, "一次最多导入 2000 行"
    valid, errors = [], []
    for ln, row in enumerate(rows[1:], start=2):
        if not any(clean_text(c) for c in row):
            continue   # 跳过空行

        def cell(key):
            i = cols.get(key)
            return clean_text(row[i]) if i is not None and i < len(row) else ""

        kind_cn = cell("kind")
        reimb_cn = cell("reimburse")
        payload = {
            "spentAt": cell("spentAt").replace(" ", "T"),
            "amount": cell("amount"),
            "category": cell("category"),
            "payMethod": cell("payMethod"),
            "kind": KIND_BY_CN.get(kind_cn, kind_cn) or "expense",
            "merchant": cell("merchant"),
            "tags": [t for t in re.split(r"[、,，;；]+", cell("tags")) if t.strip()],
            "reimburse": REIMB_BY_CN.get(reimb_cn, reimb_cn) or "none",
            "note": cell("note"),
        }
        data, err = validate_entry(payload)
        if err:
            errors.append({"line": ln, "error": err})
        else:
            valid.append(data)
    if not valid and not errors:
        return None, "CSV 没有数据行"
    return {"valid": valid, "errors": errors}, None


def import_preview_row(data):
    return {"amount": data["amount"], "category": data["category"],
            "payMethod": data["pay_method"], "spentAt": data["spent_at"],
            "kind": data["kind"], "merchant": data["merchant"], "note": data["note"]}


def recurring_dict(r):
    return {"id": r["id"], "kind": r["kind"], "amount": r["amount"],
            "category": r["category"], "payMethod": r["pay_method"],
            "merchant": r["merchant"], "tags": json.loads(r["tags"] or "[]"),
            "reimburse": r["reimburse"], "note": r["note"],
            "dayOfMonth": r["day_of_month"], "active": bool(r["active"]),
            "lastRun": r["last_run"], "createdAt": r["created_at"]}


def validate_recurring(payload):
    try:
        day = int(payload.get("dayOfMonth"))
    except (TypeError, ValueError):
        return None, "每月日期须为 1–28 的整数"
    if not 1 <= day <= 28:
        return None, "每月日期须为 1–28 的整数"
    base = dict(payload)
    base["spentAt"] = "2000-01-%02dT09:00" % day   # 借道完整校验，实际生成时用当月日期
    data, err = validate_entry(base)
    if err:
        return None, err
    data["day_of_month"] = day
    return data, None


def list_recurring(uid):
    with _db_lock, db() as conn:
        rows = conn.execute("SELECT * FROM recurring WHERE user_id=? ORDER BY id DESC LIMIT 100",
                            (uid,)).fetchall()
    return [recurring_dict(r) for r in rows]


def create_recurring(uid, data):
    now = datetime.now(BJT).isoformat(timespec="seconds")
    with _db_lock, db() as conn:
        cur = conn.execute(
            "INSERT INTO recurring (user_id,kind,amount,category,pay_method,merchant,tags,reimburse,note,"
            "day_of_month,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (uid, data["kind"], data["amount"], data["category"], data["pay_method"],
             data["merchant"], data["tags"], data["reimburse"], data["note"],
             data["day_of_month"], now),
        )
        r = conn.execute("SELECT * FROM recurring WHERE id=?", (cur.lastrowid,)).fetchone()
    return recurring_dict(r)


def update_recurring(uid, rid, payload):
    """仅传 active 可暂停/恢复；其余情况整条更新。"""
    active = None
    if "active" in payload:
        if payload.get("active") not in (True, False, 0, 1):
            return None, "active 须为布尔值", 400
        active = 1 if payload.get("active") else 0
    only_active = set(payload.keys()) <= {"active"}
    data = None
    if not only_active:
        data, err = validate_recurring(payload)
        if err:
            return None, err, 400
    with _db_lock, db() as conn:
        if only_active:
            if active is None:
                return None, "没有可更新的字段", 400
            cur = conn.execute("UPDATE recurring SET active=? WHERE id=? AND user_id=?",
                               (active, rid, uid))
        else:
            cur = conn.execute(
                "UPDATE recurring SET kind=?, amount=?, category=?, pay_method=?, merchant=?,"
                " tags=?, reimburse=?, note=?, day_of_month=?, active=COALESCE(?, active)"
                " WHERE id=? AND user_id=?",
                (data["kind"], data["amount"], data["category"], data["pay_method"],
                 data["merchant"], data["tags"], data["reimburse"], data["note"],
                 data["day_of_month"], active, rid, uid),
            )
        if cur.rowcount == 0:
            return None, "周期规则不存在", 404
        r = conn.execute("SELECT * FROM recurring WHERE id=?", (rid,)).fetchone()
    return recurring_dict(r), None, 200


def delete_recurring(uid, rid):
    with _db_lock, db() as conn:
        cur = conn.execute("DELETE FROM recurring WHERE id=? AND user_id=?", (rid, uid))
    return cur.rowcount > 0


def run_recurring(uid=None):
    """到期自动生成账目：每月 day_of_month 日 09:00 记一笔，当月只生成一次。
    先原子占位 last_run 再入账，防并发重复。"""
    now = datetime.now(BJT)
    month = now.strftime("%Y-%m")
    q = "SELECT * FROM recurring WHERE active=1 AND (last_run IS NULL OR last_run < ?)"
    args = [month]
    if uid is not None:
        q += " AND user_id=?"
        args.append(uid)
    with _db_lock, db() as conn:
        rows = conn.execute(q, args).fetchall()
    n = 0
    for r in rows:
        if now.day < r["day_of_month"]:
            continue
        with _db_lock, db() as conn:
            claim = conn.execute(
                "UPDATE recurring SET last_run=? WHERE id=? AND (last_run IS NULL OR last_run < ?)",
                (month, r["id"], month),
            )
        if claim.rowcount == 0:
            continue
        data = {"amount": r["amount"], "category": r["category"], "pay_method": r["pay_method"],
                "spent_at": "%s-%02dT09:00:00+08:00" % (month, r["day_of_month"]),
                "note": r["note"], "kind": r["kind"], "merchant": r["merchant"],
                "tags": r["tags"], "reimburse": r["reimburse"]}
        create_entry(r["user_id"], data, source="recurring")
        n += 1
    return n


def recurring_worker():
    while True:
        try:
            run_recurring()
        except Exception:
            pass
        time.sleep(RECUR_INTERVAL)


def month_stats(uid, month):
    with _db_lock, db() as conn:
        u = conn.execute("SELECT currency,monthly_limit,category_budgets FROM users WHERE id=?", (uid,)).fetchone()
        agg = conn.execute(
            "SELECT COUNT(*) AS n,"
            " COALESCE(SUM(CASE WHEN kind='expense' THEN amount ELSE 0 END),0) AS s,"
            " COALESCE(SUM(CASE WHEN kind='income' THEN amount ELSE 0 END),0) AS i,"
            " COALESCE(SUM(CASE WHEN kind='expense' THEN 1 ELSE 0 END),0) AS ne,"
            " COALESCE(SUM(CASE WHEN kind='income' THEN 1 ELSE 0 END),0) AS ni"
            " FROM entries WHERE user_id=? AND substr(spent_at,1,7)=? AND deleted_at IS NULL", (uid, month)
        ).fetchone()
        by_cat = conn.execute(
            "SELECT category, SUM(amount) AS s, COUNT(*) AS n FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL"
            " GROUP BY category ORDER BY s DESC",
            (uid, month),
        ).fetchall()
        by_pay = conn.execute(
            "SELECT pay_method, SUM(amount) AS s, COUNT(*) AS n FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL"
            " GROUP BY pay_method ORDER BY s DESC",
            (uid, month),
        ).fetchall()
    total = round(agg["s"], 2)
    income = round(agg["i"], 2)
    limit = u["monthly_limit"] if u else None
    return {
        "month": month, "total": total, "count": agg["n"],
        "incomeTotal": income, "expenseCount": agg["ne"], "incomeCount": agg["ni"],
        "balance": round(income - total, 2),
        "currency": u["currency"] if u else "CNY",
        "monthlyLimit": limit,
        "percent": round(total / limit * 100, 1) if limit else None,
        "categoryBudgets": json.loads(u["category_budgets"] or "{}") if u else {},
        "byCategory": [{"category": r["category"], "total": round(r["s"], 2), "count": r["n"]} for r in by_cat],
        "byMethod": [{"method": r["pay_method"], "total": round(r["s"], 2), "count": r["n"]} for r in by_pay],
    }


def summary_text(uid, month):
    """月度账单 → MOSS 播报文字（≤500 字）。返回 (text, stats)。"""
    s = month_stats(uid, month)
    y, m = month.split("-")
    head = "%s年%d月账单播报：" % (y, int(m))
    if s["count"] == 0:
        return head + "本月还没有记账记录。", s
    unit = {"CNY": "元", "USD": "美元", "EUR": "欧元", "JPY": "日元",
            "GBP": "英镑", "HKD": "港币", "TWD": "新台币"}.get(s["currency"], s["currency"])
    fmt = lambda v: ("%g" % v) + unit
    parts = ["支出合计%s，共%d笔" % (fmt(s["total"]), s["expenseCount"])]
    if s["incomeCount"]:
        parts.append("收入%s" % fmt(s["incomeTotal"]))
        parts.append("结余%s" % fmt(s["balance"]))
    if s["byCategory"]:
        top = s["byCategory"][0]
        parts.append("最大支出分类是%s，共%s" % (top["category"], fmt(top["total"])))
    if s["monthlyLimit"]:
        parts.append("本月预算上限%s，已使用百分之%g" % (fmt(s["monthlyLimit"]), s["percent"]))
        if s["percent"] >= 100:
            parts.append("注意，支出已超出预算上限")
    return (head + "；".join(parts) + "。")[:500], s


def user_categories(uid):
    """默认分类 + 该用户用过的自定义分类（去重，默认在前）。"""
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT category FROM entries WHERE user_id=? AND deleted_at IS NULL ORDER BY category", (uid,)
        ).fetchall()
    used = [r["category"] for r in rows]
    return CATEGORIES + [c for c in used if c not in CATEGORIES]


def category_color_map(uid):
    """分类→颜色：默认分类固定色，自定义分类按序取 20 色板，用户覆盖优先。"""
    with _db_lock, db() as conn:
        row = conn.execute("SELECT category_colors FROM users WHERE id=?", (uid,)).fetchone()
    overrides = json.loads(row["category_colors"] or "{}") if row else {}
    out = {}
    custom_i = 0
    for c in user_categories(uid):
        if c in overrides:
            out[c] = overrides[c]
        elif c in DEFAULT_CATEGORY_COLORS:
            out[c] = DEFAULT_CATEGORY_COLORS[c]
        else:
            out[c] = PALETTE[(len(CATEGORIES) + custom_i) % len(PALETTE)]
            custom_i += 1
    for c, v in overrides.items():
        out.setdefault(c, v)   # 尚未使用的分类的预设色也一并返回
    return out


# —— 第三部分：上传 / AI 识别 / 草稿 ——

def parse_multipart(body, boundary):
    """最小 multipart 解析（Python 3.13+ 已移除 cgi 模块）。返回 [(filename, mime, content)]。"""
    files = []
    for part in body.split(b"--" + boundary):
        if part in (b"", b"--", b"--\r\n", b"\r\n"):
            continue
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        head, sep, content = part.partition(b"\r\n\r\n")
        if not sep:
            continue
        headers = head.decode("utf-8", "replace")
        m = re.search(r'filename="([^"]*)"', headers)
        if not m or not m.group(1):
            continue
        ct = re.search(r"Content-Type:\s*([^\r\n]+)", headers, re.I)
        files.append((m.group(1), ct.group(1).strip() if ct else "application/octet-stream", content))
    return files


def ollama_online():
    now = time.time()
    if now - _ollama_probe[0] < 10:
        return _ollama_probe[1]
    try:
        with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=3) as r:
            ok = r.status == 200
    except Exception:
        ok = False
    _ollama_probe[:] = [now, ok]
    return ok


def normalize_ai_fields(data):
    out = {"amount": None, "category": None, "pay_method": None, "spent_at": None, "note": None}
    try:
        a = float(data.get("amount"))
        if math.isfinite(a) and 0 < a <= 1e9:
            out["amount"] = round(a, 2)
    except (TypeError, ValueError):
        pass
    cat = clean_text(str(data.get("category") or ""))
    if 1 <= len(cat) <= 12:
        out["category"] = cat
    pay = str(data.get("payMethod") or "").strip()
    if pay not in PAY_METHODS:
        pay = next((std for std in PAY_METHODS if std != "其他" and std in pay), None)
    out["pay_method"] = pay
    out["spent_at"] = parse_spent_at(str(data.get("spentAt") or ""))
    note = clean_text(str(data.get("note") or ""))[:200]
    out["note"] = note or None
    return out


def ai_extract(text=None, image_b64=None):
    """调 Ollama 视觉模型提取字段。返回 (fields, raw)；失败抛异常。"""
    if AI_MOCK:
        return ({"amount": 12.34, "category": "餐饮", "pay_method": "微信",
                 "spent_at": None, "note": "模拟识别"}, '{"mock": true}')
    msg = {"role": "user", "content": EXTRACT_PROMPT}
    if text:
        msg["content"] += "\n\n票据文本：\n" + text[:12000]
    if image_b64:
        msg["images"] = [image_b64]
    body = json.dumps({"model": VISION_MODEL, "messages": [msg], "stream": False,
                       "options": {"temperature": 0}}).encode()
    req = urllib.request.Request(OLLAMA_URL + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read().decode("utf-8"))
    raw = resp.get("message", {}).get("content", "")
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise RuntimeError("模型未返回 JSON")
    try:
        data = json.loads(m.group(0))
    except ValueError:
        raise RuntimeError("模型返回的 JSON 无法解析")
    return normalize_ai_fields(data), raw


def pdf_text(path):
    from pypdf import PdfReader
    reader = PdfReader(path)
    return "\n".join((page.extract_text() or "") for page in reader.pages[:20])


def process_upload(upload_id):
    with _db_lock, db() as conn:
        u = conn.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
        if not u:
            return
        conn.execute("UPDATE uploads SET status='processing' WHERE id=?", (upload_id,))
    path = os.path.join(UPLOAD_DIR, str(u["user_id"]), u["stored_name"])
    try:
        ext = os.path.splitext(u["stored_name"])[1].lower()
        if ext in IMAGE_EXTS:
            with open(path, "rb") as f:
                fields, raw = ai_extract(image_b64=base64.b64encode(f.read()).decode())
        elif ext in PDF_EXTS:
            text = pdf_text(path)
            if not text.strip():
                raise RuntimeError("PDF 无可提取文本（扫描件请改用截图上传）")
            fields, raw = ai_extract(text=text)
        else:
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", "replace")
            fields, raw = ai_extract(text=text)
        now = datetime.now(BJT).isoformat(timespec="seconds")
        with _db_lock, db() as conn:
            conn.execute(
                "INSERT INTO drafts (user_id,upload_id,amount,category,pay_method,spent_at,note,raw,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (u["user_id"], upload_id, fields["amount"], fields["category"], fields["pay_method"],
                 fields["spent_at"], fields["note"], raw[:4000], now),
            )
            conn.execute("UPDATE uploads SET status='done' WHERE id=?", (upload_id,))
    except Exception as e:
        with _db_lock, db() as conn:
            conn.execute("UPDATE uploads SET status='failed', error=? WHERE id=?",
                         (str(e)[:200], upload_id))


def ai_worker():
    while True:
        upload_id = _ai_queue.get()
        try:
            process_upload(upload_id)
        except Exception:
            pass
        finally:
            _ai_queue.task_done()


def requeue_pending():
    """重启后把中断的上传任务重新入队。"""
    with _db_lock, db() as conn:
        rows = conn.execute("SELECT id FROM uploads WHERE status IN ('queued','processing')").fetchall()
        conn.execute("UPDATE uploads SET status='queued' WHERE status='processing'")
    for r in rows:
        _ai_queue.put(r["id"])


def save_uploads(uid, files):
    saved, rejected = [], []
    updir = os.path.join(UPLOAD_DIR, str(uid))
    os.makedirs(updir, exist_ok=True)
    now = datetime.now(BJT).isoformat(timespec="seconds")
    for filename, mime, content in files:
        name = clean_text(os.path.basename(filename.replace("\\", "/")))[:120]
        ext = os.path.splitext(name)[1].lower()
        if ext not in ALLOWED_EXTS:
            rejected.append({"filename": name, "reason": "不支持的文件类型（图片/PDF/文本）"})
            continue
        if not content:
            rejected.append({"filename": name, "reason": "文件为空"})
            continue
        if len(content) > MAX_FILE_SIZE:
            rejected.append({"filename": name, "reason": "超过单文件 8MB 上限"})
            continue
        stored = secrets.token_hex(8) + ext
        with open(os.path.join(updir, stored), "wb") as f:
            f.write(content)
        with _db_lock, db() as conn:
            cur = conn.execute(
                "INSERT INTO uploads (user_id,filename,stored_name,mime,size,status,created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (uid, name, stored, mime[:100], len(content), "queued", now),
            )
        _ai_queue.put(cur.lastrowid)
        saved.append({"id": cur.lastrowid, "filename": name, "status": "queued"})
    return saved, rejected


def list_uploads(uid):
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT * FROM uploads WHERE user_id=? ORDER BY id DESC LIMIT 50", (uid,)
        ).fetchall()
        out = []
        for r in rows:
            ds = conn.execute("SELECT id,status FROM drafts WHERE upload_id=?", (r["id"],)).fetchall()
            out.append({"id": r["id"], "filename": r["filename"], "status": r["status"],
                        "error": r["error"], "size": r["size"], "createdAt": r["created_at"],
                        "isImage": os.path.splitext(r["stored_name"])[1].lower() in IMAGE_EXTS,
                        "drafts": [{"id": d["id"], "status": d["status"]} for d in ds]})
    return out


def draft_dict(r, filename=None):
    return {"id": r["id"], "uploadId": r["upload_id"], "filename": filename,
            "amount": r["amount"], "category": r["category"], "payMethod": r["pay_method"],
            "spentAt": r["spent_at"], "note": r["note"], "status": r["status"],
            "createdAt": r["created_at"]}


def list_drafts(uid, status="pending"):
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT d.*, u.filename FROM drafts d JOIN uploads u ON u.id=d.upload_id"
            " WHERE d.user_id=? AND d.status=? ORDER BY d.id DESC LIMIT 100",
            (uid, status),
        ).fetchall()
    return [draft_dict(r, r["filename"]) for r in rows]


def confirm_draft(uid, did, overrides):
    with _db_lock, db() as conn:
        d = conn.execute(
            "SELECT * FROM drafts WHERE id=? AND user_id=? AND status='pending'", (did, uid)
        ).fetchone()
    if not d:
        return None, "待确认条目不存在或已处理", 404
    merged = {
        "amount": overrides.get("amount", d["amount"]),
        "category": overrides.get("category") or d["category"] or "其他",
        "payMethod": overrides.get("payMethod") or d["pay_method"] or "其他",
        "spentAt": overrides.get("spentAt") or d["spent_at"],
        "note": overrides.get("note") if overrides.get("note") is not None else d["note"],
        "kind": overrides.get("kind") or "expense",
        "merchant": overrides.get("merchant") or "",
        "tags": overrides.get("tags") or [],
        "reimburse": overrides.get("reimburse") or "none",
    }
    if merged["amount"] is None:
        return None, "请补全金额", 400
    if not merged["spentAt"]:
        return None, "请补全消费时间", 400
    data, err = validate_entry(merged)
    if err:
        return None, err, 400
    entry = create_entry(uid, data, source="ocr", upload_id=d["upload_id"])
    with _db_lock, db() as conn:
        conn.execute("UPDATE drafts SET status='confirmed' WHERE id=?", (did,))
    return entry, None, 200


def discard_draft(uid, did):
    with _db_lock, db() as conn:
        cur = conn.execute(
            "UPDATE drafts SET status='discarded' WHERE id=? AND user_id=? AND status='pending'",
            (did, uid),
        )
    return cur.rowcount > 0


def delete_upload(uid, upid):
    with _db_lock, db() as conn:
        u = conn.execute("SELECT * FROM uploads WHERE id=? AND user_id=?", (upid, uid)).fetchone()
        if not u:
            return False
        conn.execute("DELETE FROM drafts WHERE upload_id=?", (upid,))
        conn.execute("DELETE FROM uploads WHERE id=?", (upid,))
    try:
        os.remove(os.path.join(UPLOAD_DIR, str(uid), u["stored_name"]))
    except OSError:
        pass
    return True


# —— 第四部分：每月自动结算 ——

def prev_month(month):
    y, m = int(month[:4]), int(month[5:7])
    return "%04d-%02d" % (y - 1, 12) if m == 1 else "%04d-%02d" % (y, m - 1)


def month_days(month):
    import calendar
    return calendar.monthrange(int(month[:4]), int(month[5:7]))[1]


def build_report(uid, month):
    """从账目现算月度报告；该月无账目返回 None。支出为主，收入另计结余。"""
    with _db_lock, db() as conn:
        u = conn.execute("SELECT currency,monthly_limit FROM users WHERE id=?", (uid,)).fetchone()
        agg = conn.execute(
            "SELECT COUNT(*) AS n,"
            " COALESCE(SUM(CASE WHEN kind='expense' THEN amount ELSE 0 END),0) AS s,"
            " COALESCE(SUM(CASE WHEN kind='income' THEN amount ELSE 0 END),0) AS i,"
            " COALESCE(SUM(CASE WHEN kind='expense' THEN 1 ELSE 0 END),0) AS ne"
            " FROM entries WHERE user_id=? AND substr(spent_at,1,7)=? AND deleted_at IS NULL", (uid, month)
        ).fetchone()
        if agg["n"] == 0:
            return None
        by_cat = conn.execute(
            "SELECT category, SUM(amount) AS s, COUNT(*) AS n FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL"
            " GROUP BY category ORDER BY s DESC",
            (uid, month),
        ).fetchall()
        by_pay = conn.execute(
            "SELECT pay_method, SUM(amount) AS s, COUNT(*) AS n FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL"
            " GROUP BY pay_method ORDER BY s DESC",
            (uid, month),
        ).fetchall()
        by_day = conn.execute(
            "SELECT substr(spent_at,9,2) AS d,"
            " COALESCE(SUM(CASE WHEN kind='expense' THEN amount ELSE 0 END),0) AS s,"
            " COALESCE(SUM(CASE WHEN kind='income' THEN amount ELSE 0 END),0) AS i,"
            " COUNT(*) AS n FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND deleted_at IS NULL GROUP BY d ORDER BY d",
            (uid, month),
        ).fetchall()
        day_cat = conn.execute(
            "SELECT substr(spent_at,9,2) AS d, category, SUM(amount) AS s FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL"
            " GROUP BY d, category", (uid, month)
        ).fetchall()
        cross = conn.execute(
            "SELECT category, pay_method, SUM(amount) AS s FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL"
            " GROUP BY category, pay_method", (uid, month)
        ).fetchall()
        merchants = conn.execute(
            "SELECT merchant, SUM(amount) AS s, COUNT(*) AS n FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND merchant<>'' AND deleted_at IS NULL"
            " GROUP BY merchant ORDER BY s DESC, merchant LIMIT 10", (uid, month)
        ).fetchall()
        tag_rows = conn.execute(
            "SELECT tags, amount FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL", (uid, month)
        ).fetchall()
        top = conn.execute(
            ENTRY_SELECT + " WHERE e.user_id=? AND substr(e.spent_at,1,7)=? AND e.kind='expense'"
            " AND e.deleted_at IS NULL ORDER BY e.amount DESC, e.id DESC LIMIT 5", (uid, month)
        ).fetchall()
        pm = prev_month(month)
        prev = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS s FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL", (uid, pm)
        ).fetchone()
    total = round(agg["s"], 2)
    income = round(agg["i"], 2)
    days = month_days(month)
    limit = u["monthly_limit"]
    prev_total = round(prev["s"], 2)
    # 分类 × 支付方式交叉表（列顺序随支付方式总额降序）
    methods = [r["pay_method"] for r in by_pay]
    cross_map = {}
    for r in cross:
        cross_map.setdefault(r["category"], {})[r["pay_method"]] = round(r["s"], 2)
    cross_rows = [{"category": r["category"], "total": round(r["s"], 2),
                   "byMethod": cross_map.get(r["category"], {})} for r in by_cat]
    # 标签统计（一笔多标签分别计入）
    tag_acc = {}
    for r in tag_rows:
        for t in json.loads(r["tags"] or "[]"):
            a = tag_acc.setdefault(t, [0.0, 0])
            a[0] += r["amount"]
            a[1] += 1
    by_tag = sorted(({"tag": t, "total": round(v[0], 2), "count": v[1]}
                     for t, v in tag_acc.items()), key=lambda x: -x["total"])[:20]
    # 第八轮②：每日分类构成（彩色堆叠柱），纯收入日为空对象
    day_cats = {}
    for r in day_cat:
        day_cats.setdefault(r["d"], {})[r["category"]] = round(r["s"], 2)
    return {
        "month": month, "total": total, "count": agg["ne"],
        "incomeTotal": income, "balance": round(income - total, 2),
        "currency": u["currency"], "days": days,
        "dailyAvg": round(total / days, 2),
        "byCategory": [{"category": r["category"], "total": round(r["s"], 2), "count": r["n"]} for r in by_cat],
        "byMethod": [{"method": r["pay_method"], "total": round(r["s"], 2), "count": r["n"]} for r in by_pay],
        "byDay": [{"day": r["d"], "total": round(r["s"], 2),
                   "income": round(r["i"], 2), "count": r["n"],
                   "cats": day_cats.get(r["d"], {})} for r in by_day],
        "crossTable": {"methods": methods, "rows": cross_rows},
        "topMerchants": [{"merchant": r["merchant"], "total": round(r["s"], 2), "count": r["n"]} for r in merchants],
        "byTag": by_tag,
        "topEntries": [entry_dict(r) for r in top],
        "prevMonth": pm, "prevTotal": prev_total,
        "changePct": round((total - prev_total) / prev_total * 100, 1) if prev_total > 0 else None,
        "monthlyLimit": limit,
        "percent": round(total / limit * 100, 1) if limit else None,
    }


def report_csv(r):
    """月报多段 CSV（UTF-8 BOM）。旧快照缺少的新段落自动跳过。"""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["智能记账月度报告", r["month"]])
    w.writerow(["结算时间", (r.get("settledAt") or "").replace("T", " ")])
    w.writerow(["币种", r.get("currency", "")])
    w.writerow(["支出合计", "%.2f" % r["total"]])
    w.writerow(["收入合计", "%.2f" % r.get("incomeTotal", 0)])
    w.writerow(["结余", "%.2f" % r.get("balance", 0)])
    w.writerow(["支出笔数", r["count"]])
    w.writerow(["日均支出", "%.2f" % r.get("dailyAvg", 0)])
    if r.get("prevTotal"):
        w.writerow(["上月支出", "%.2f" % r["prevTotal"],
                    "环比%", r.get("changePct") if r.get("changePct") is not None else ""])
    if r.get("monthlyLimit"):
        w.writerow(["月上限", "%.2f" % r["monthlyLimit"], "已用%", r.get("percent", "")])
    w.writerow([])
    w.writerow(["分类支出"])
    w.writerow(["分类", "金额", "笔数"])
    for c in r.get("byCategory", []):
        w.writerow([c["category"], "%.2f" % c["total"], c["count"]])
    w.writerow([])
    w.writerow(["支付方式"])
    w.writerow(["方式", "金额", "笔数"])
    for m in r.get("byMethod", []):
        w.writerow([m["method"], "%.2f" % m["total"], m["count"]])
    ct = r.get("crossTable")
    if ct and ct.get("rows"):
        w.writerow([])
        w.writerow(["分类×支付方式交叉表（支出）"])
        w.writerow(["分类"] + ct["methods"] + ["合计"])
        for row in ct["rows"]:
            w.writerow([row["category"]] +
                       ["%.2f" % row["byMethod"][m] if m in row["byMethod"] else "" for m in ct["methods"]] +
                       ["%.2f" % row["total"]])
    if r.get("topMerchants"):
        w.writerow([])
        w.writerow(["商家 TOP"])
        w.writerow(["商家", "金额", "笔数"])
        for m in r["topMerchants"]:
            w.writerow([m["merchant"], "%.2f" % m["total"], m["count"]])
    if r.get("byTag"):
        w.writerow([])
        w.writerow(["标签统计（支出，一笔多标签分别计入）"])
        w.writerow(["标签", "金额", "笔数"])
        for t in r["byTag"]:
            w.writerow([t["tag"], "%.2f" % t["total"], t["count"]])
    w.writerow([])
    w.writerow(["每日明细"])
    w.writerow(["日期", "支出", "收入", "笔数"])
    for d in r.get("byDay", []):
        w.writerow([r["month"] + "-" + d["day"], "%.2f" % d["total"],
                    "%.2f" % d.get("income", 0), d.get("count", "")])
    if r.get("topEntries"):
        w.writerow([])
        w.writerow(["大额支出 TOP5"])
        w.writerow(["时间", "分类", "商家", "金额", "支付方式", "备注"])
        for e in r["topEntries"]:
            w.writerow([e["spentAt"].replace("T", " "), e["category"], e.get("merchant", ""),
                        "%.2f" % e["amount"], e["payMethod"], e.get("note", "")])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def settle_month(uid, month):
    """生成/刷新月结算快照（UPSERT）。无账目返回 None。"""
    report = build_report(uid, month)
    if report is None:
        return None
    now = datetime.now(BJT).isoformat(timespec="seconds")
    with _db_lock, db() as conn:
        conn.execute(
            "INSERT INTO settlements (user_id,month,total,count,report,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(user_id,month) DO UPDATE SET total=excluded.total, count=excluded.count,"
            " report=excluded.report, updated_at=excluded.updated_at",
            (uid, month, report["total"], report["count"],
             json.dumps(report, ensure_ascii=False), now, now),
        )
        r = conn.execute("SELECT updated_at FROM settlements WHERE user_id=? AND month=?",
                         (uid, month)).fetchone()
    report["settledAt"] = r["updated_at"]
    return report


def get_settlement(uid, month):
    with _db_lock, db() as conn:
        r = conn.execute("SELECT report,updated_at FROM settlements WHERE user_id=? AND month=?",
                         (uid, month)).fetchone()
    if not r:
        return None
    report = json.loads(r["report"])
    report["settledAt"] = r["updated_at"]
    return report


def list_settlements(uid):
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT month,total,count,updated_at FROM settlements WHERE user_id=?"
            " ORDER BY month DESC LIMIT 120", (uid,)
        ).fetchall()
    return [{"month": r["month"], "total": r["total"], "count": r["count"],
             "settledAt": r["updated_at"]} for r in rows]


def settle_due(uid=None):
    """把所有已结束月份中有账目但尚未结算的月份补结算（开机/每小时/查看列表时触发）。"""
    cur = datetime.now(BJT).strftime("%Y-%m")
    with _db_lock, db() as conn:
        q = ("SELECT DISTINCT user_id, substr(spent_at,1,7) AS m FROM entries"
             " WHERE substr(spent_at,1,7) < ? AND deleted_at IS NULL")
        args = [cur]
        if uid is not None:
            q += " AND user_id=?"
            args.append(uid)
        pairs = conn.execute(q, args).fetchall()
        done = {(r["user_id"], r["month"]) for r in
                conn.execute("SELECT user_id,month FROM settlements").fetchall()}
    n = 0
    for r in pairs:
        if (r["user_id"], r["m"]) not in done:
            if settle_month(r["user_id"], r["m"]) is not None:
                n += 1
    return n


def settlement_worker():
    while True:
        try:
            settle_due()
        except Exception:
            pass
        time.sleep(SETTLE_INTERVAL)


# —— 第五部分：月支出上限提醒 ——
ALERT_WARN_PCT = 80.0


def check_limit(uid, month):
    """记账/改账/改上限后检查月占比，达到 80% 记 warn、100% 记 danger。
    每月每级只一条（UPSERT），占比上升时刷新并重新亮起横幅。
    第九轮①：同时检查分类预算（超支 100% 记 cat_alerts）。"""
    if not MONTH_RE.match(month):
        return None
    with _db_lock, db() as conn:
        u = conn.execute("SELECT monthly_limit,category_budgets FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            return None
        total = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS s FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL",
            (uid, month),
        ).fetchone()["s"]
        cat_rows = conn.execute(
            "SELECT category, SUM(amount) AS s FROM entries"
            " WHERE user_id=? AND substr(spent_at,1,7)=? AND kind='expense' AND deleted_at IS NULL"
            " GROUP BY category", (uid, month)
        ).fetchall()
    check_category_budgets(uid, month, u["category_budgets"],
                           {r["category"]: r["s"] for r in cat_rows})
    limit = u["monthly_limit"]
    if not limit:
        return None
    pct = round(total / limit * 100, 1)
    level = "danger" if pct >= 100 else "warn" if pct >= ALERT_WARN_PCT else None
    if not level:
        # 占比回落到 80% 以下（删账/上调上限）：旧提醒自动收起
        with _db_lock, db() as conn:
            conn.execute("UPDATE alerts SET acked=1 WHERE user_id=? AND month=? AND acked=0",
                         (uid, month))
        return None
    if level == "warn":
        # 从超支回落到预警区间：收起 danger，只留 warn
        with _db_lock, db() as conn:
            conn.execute("UPDATE alerts SET acked=1 WHERE user_id=? AND month=? AND level='danger'",
                         (uid, month))
    else:
        # 超支覆盖预警：收起 warn，只留 danger
        with _db_lock, db() as conn:
            conn.execute("UPDATE alerts SET acked=1 WHERE user_id=? AND month=? AND level='warn'",
                         (uid, month))
    now = datetime.now(BJT).isoformat(timespec="seconds")
    with _db_lock, db() as conn:
        conn.execute(
            "INSERT INTO alerts (user_id,month,level,percent,total,monthly_limit,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(user_id,month,level) DO UPDATE SET percent=excluded.percent,"
            " total=excluded.total, monthly_limit=excluded.monthly_limit,"
            " acked=CASE WHEN excluded.percent > alerts.percent THEN 0 ELSE alerts.acked END,"
            " updated_at=excluded.updated_at",
            (uid, month, level, pct, round(total, 2), limit, now, now),
        )
        r = conn.execute("SELECT id FROM alerts WHERE user_id=? AND month=? AND level=?",
                         (uid, month, level)).fetchone()
    return {"id": r["id"], "month": month, "level": level, "percent": pct,
            "total": round(total, 2), "monthlyLimit": limit}


def list_alerts(uid, month):
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT * FROM alerts WHERE user_id=? AND month=?"
            " ORDER BY CASE level WHEN 'danger' THEN 0 ELSE 1 END, id DESC",
            (uid, month),
        ).fetchall()
    return [{"id": r["id"], "month": r["month"], "level": r["level"], "percent": r["percent"],
             "total": r["total"], "monthlyLimit": r["monthly_limit"], "acked": bool(r["acked"]),
             "createdAt": r["created_at"], "updatedAt": r["updated_at"]} for r in rows]


def ack_alert(uid, aid):
    with _db_lock, db() as conn:
        cur = conn.execute("UPDATE alerts SET acked=1 WHERE id=? AND user_id=?", (aid, uid))
    return cur.rowcount > 0


# —— 第九轮①：分类预算超支提醒 ——

def check_category_budgets(uid, month, budgets_json, cat_totals):
    """分类支出达到预算 100% 记一条 cat_alerts（UPSERT，占比上升重新亮起）；
    回落到预算内或预算被取消时自动收起。"""
    budgets = json.loads(budgets_json or "{}")
    now = datetime.now(BJT).isoformat(timespec="seconds")
    over = {}
    for cat, budget in budgets.items():
        if not isinstance(budget, (int, float)) or budget <= 0:
            continue
        total = round(cat_totals.get(cat, 0), 2)
        pct = round(total / budget * 100, 1)
        if pct >= 100:
            over[cat] = (pct, total, budget)
    with _db_lock, db() as conn:
        rows = conn.execute("SELECT id,category FROM cat_alerts WHERE user_id=? AND month=? AND acked=0",
                            (uid, month)).fetchall()
        for r in rows:
            if r["category"] not in over:
                conn.execute("UPDATE cat_alerts SET acked=1 WHERE id=?", (r["id"],))
        for cat, (pct, total, budget) in over.items():
            conn.execute(
                "INSERT INTO cat_alerts (user_id,month,category,percent,total,budget,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)"
                " ON CONFLICT(user_id,month,category) DO UPDATE SET percent=excluded.percent,"
                " total=excluded.total, budget=excluded.budget,"
                " acked=CASE WHEN excluded.percent > cat_alerts.percent THEN 0 ELSE cat_alerts.acked END,"
                " updated_at=excluded.updated_at",
                (uid, month, cat, pct, total, budget, now, now),
            )


def list_cat_alerts(uid, month):
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT * FROM cat_alerts WHERE user_id=? AND month=? ORDER BY percent DESC, id DESC",
            (uid, month),
        ).fetchall()
    return [{"id": r["id"], "month": r["month"], "category": r["category"],
             "percent": r["percent"], "total": r["total"], "budget": r["budget"],
             "acked": bool(r["acked"]), "createdAt": r["created_at"],
             "updatedAt": r["updated_at"]} for r in rows]


def ack_cat_alert(uid, aid):
    with _db_lock, db() as conn:
        cur = conn.execute("UPDATE cat_alerts SET acked=1 WHERE id=? AND user_id=?", (aid, uid))
    return cur.rowcount > 0


# —— 第九轮③：回收站（软删除 30 天自动清理） ——

def list_trash(uid):
    with _db_lock, db() as conn:
        rows = conn.execute(
            ENTRY_SELECT + " WHERE e.user_id=? AND e.deleted_at IS NOT NULL"
            " ORDER BY e.deleted_at DESC, e.id DESC LIMIT 200", (uid,)
        ).fetchall()
    out = []
    for r in rows:
        d = entry_dict(r)
        d["deletedAt"] = r["deleted_at"]
        out.append(d)
    return out


def restore_entry(uid, eid):
    now = datetime.now(BJT).isoformat(timespec="seconds")
    with _db_lock, db() as conn:
        cur = conn.execute(
            "UPDATE entries SET deleted_at=NULL, updated_at=?"
            " WHERE id=? AND user_id=? AND deleted_at IS NOT NULL", (now, eid, uid))
        if cur.rowcount == 0:
            return None
        r = conn.execute(ENTRY_SELECT + " WHERE e.id=?", (eid,)).fetchone()
    check_limit(uid, r["spent_at"][:7])   # 恢复后占比回升，可能重新亮起提醒
    return entry_dict(r)


def purge_entry(uid, eid):
    """彻底删除：仅限已在回收站的本人账目。"""
    with _db_lock, db() as conn:
        cur = conn.execute("DELETE FROM entries WHERE id=? AND user_id=? AND deleted_at IS NOT NULL",
                           (eid, uid))
    return cur.rowcount > 0


def empty_trash(uid):
    with _db_lock, db() as conn:
        cur = conn.execute("DELETE FROM entries WHERE user_id=? AND deleted_at IS NOT NULL", (uid,))
    return cur.rowcount


def purge_expired_trash():
    cutoff = (datetime.now(BJT) - timedelta(days=TRASH_KEEP_DAYS)).isoformat(timespec="seconds")
    with _db_lock, db() as conn:
        cur = conn.execute("DELETE FROM entries WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                           (cutoff,))
    return cur.rowcount


def trash_worker():
    while True:
        try:
            purge_expired_trash()
        except Exception:
            pass
        time.sleep(TRASH_PURGE_INTERVAL)


# —— 第九轮②：趋势洞察（实时聚合，不改结算快照口径） ——

def _month_list(n):
    """从当前月倒推 n 个月的 YYYY-MM 列表（升序）。"""
    now = datetime.now(BJT)
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        out.append("%04d-%02d" % (y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


def build_trends(uid, months, cats):
    month_list = _month_list(months)
    lo, hi = month_list[0], month_list[-1]
    with _db_lock, db() as conn:
        u = conn.execute("SELECT currency FROM users WHERE id=?", (uid,)).fetchone()
        rows = conn.execute(
            "SELECT substr(spent_at,1,7) AS m,"
            " COALESCE(SUM(CASE WHEN kind='expense' THEN amount ELSE 0 END),0) AS e,"
            " COALESCE(SUM(CASE WHEN kind='income' THEN amount ELSE 0 END),0) AS i"
            " FROM entries WHERE user_id=? AND deleted_at IS NULL"
            " AND substr(spent_at,1,7)>=? AND substr(spent_at,1,7)<=? GROUP BY m",
            (uid, lo, hi),
        ).fetchall()
        cat_rows = []
        if cats:
            ph = ",".join("?" * len(cats))
            cat_rows = conn.execute(
                "SELECT substr(spent_at,1,7) AS m, category, SUM(amount) AS s FROM entries"
                " WHERE user_id=? AND kind='expense' AND deleted_at IS NULL"
                " AND category IN (%s)"
                " AND substr(spent_at,1,7)>=? AND substr(spent_at,1,7)<=?"
                " GROUP BY m, category" % ph,
                [uid] + list(cats) + [lo, hi],
            ).fetchall()
    by_m = {r["m"]: (round(r["e"], 2), round(r["i"], 2)) for r in rows}
    series = []
    for m in month_list:
        e, i = by_m.get(m, (0.0, 0.0))
        series.append({"month": m, "expense": e, "income": i, "balance": round(i - e, 2)})
    te = round(sum(s["expense"] for s in series), 2)
    ti = round(sum(s["income"] for s in series), 2)
    active = [s for s in series if s["expense"] > 0 or s["income"] > 0]
    spent = [s for s in series if s["expense"] > 0]
    max_s = max(spent, key=lambda s: s["expense"]) if spent else None
    min_s = min(spent, key=lambda s: s["expense"]) if spent else None
    summary = {
        "totalExpense": te, "totalIncome": ti, "balance": round(ti - te, 2),
        "activeMonths": len(active),
        "avgExpense": round(te / len(active), 2) if active else 0,
        "savingsRate": round((ti - te) / ti * 100, 1) if ti > 0 else None,
        "maxMonth": {"month": max_s["month"], "expense": max_s["expense"]} if max_s else None,
        "minMonth": {"month": min_s["month"], "expense": min_s["expense"]} if min_s else None,
    }
    cat_map = {}
    for r in cat_rows:
        cat_map.setdefault(r["category"], {})[r["m"]] = round(r["s"], 2)
    categories = [{"category": c,
                   "points": [{"month": m, "total": cat_map.get(c, {}).get(m, 0)} for m in month_list]}
                  for c in cats]
    return {"months": months, "range": {"from": lo, "to": hi},
            "currency": u["currency"] if u else "CNY",
            "series": series, "summary": summary, "categories": categories}


# —— 第九轮③：整库备份 / 恢复（只增不覆盖） ——

def build_backup(uid):
    with _db_lock, db() as conn:
        rows = conn.execute(
            "SELECT * FROM entries WHERE user_id=? AND deleted_at IS NULL ORDER BY id LIMIT ?",
            (uid, MAX_BACKUP_ENTRIES + 1)).fetchall()
        rules = conn.execute(
            "SELECT * FROM recurring WHERE user_id=? ORDER BY id LIMIT ?",
            (uid, MAX_BACKUP_RULES + 1)).fetchall()
    truncated = len(rows) > MAX_BACKUP_ENTRIES or len(rules) > MAX_BACKUP_RULES
    return {
        "app": "ledger", "version": 1,
        "exportedAt": datetime.now(BJT).isoformat(timespec="seconds"),
        "profile": get_profile(uid),
        "entries": [entry_dict(r) for r in rows[:MAX_BACKUP_ENTRIES]],
        "recurring": [recurring_dict(r) for r in rules[:MAX_BACKUP_RULES]],
        "truncated": truncated,
    }


def restore_backup(uid, payload):
    """两阶段：confirm=false 预览校验结果；true 逐条入账（source=backup）+新增周期规则。
    只增不覆盖：不改动既有账目，profile 段仅供参考不自动应用。"""
    backup = payload.get("backup")
    if not isinstance(backup, dict) or backup.get("app") != "ledger" or backup.get("version") != 1:
        return None, "不是有效的记账站备份文件（app=ledger, version=1）"
    entries = backup.get("entries")
    rules = backup.get("recurring") or []
    if not isinstance(entries, list) or not isinstance(rules, list):
        return None, "备份内容格式不正确"
    if len(entries) > MAX_BACKUP_ENTRIES:
        return None, "备份账目超过 %d 条上限" % MAX_BACKUP_ENTRIES
    if len(rules) > MAX_BACKUP_RULES:
        return None, "备份周期规则超过 %d 条上限" % MAX_BACKUP_RULES
    valid, errors = [], []
    for i, item in enumerate(entries):
        if not isinstance(item, dict):
            errors.append({"index": i + 1, "kind": "entry", "error": "账目格式不正确"})
            continue
        data, err = validate_entry(item)   # 不传 uid：票据不随备份迁移，uploadId 一律置空防跨库关联
        if err:
            errors.append({"index": i + 1, "kind": "entry", "error": err})
        else:
            data["upload_id"] = None
            valid.append(data)
    valid_rules, rule_errors = [], []
    for i, item in enumerate(rules):
        if not isinstance(item, dict):
            rule_errors.append({"index": i + 1, "kind": "rule", "error": "规则格式不正确"})
            continue
        data, err = validate_recurring(item)
        if err:
            rule_errors.append({"index": i + 1, "kind": "rule", "error": err})
        else:
            data["_active"] = bool(item.get("active", True))
            valid_rules.append(data)
    all_errors = (errors + rule_errors)[:50]
    if not payload.get("confirm"):
        return {"confirmed": False,
                "validEntries": len(valid), "errorEntries": len(errors),
                "validRules": len(valid_rules), "errorRules": len(rule_errors),
                "errors": all_errors}, None
    imported = 0
    for data in valid:
        create_entry(uid, data, source="backup")
        imported += 1
    imported_rules = 0
    for data in valid_rules:
        active = data.pop("_active", True)
        r = create_recurring(uid, data)
        if not active:
            with _db_lock, db() as conn:
                conn.execute("UPDATE recurring SET active=0 WHERE id=? AND user_id=?", (r["id"], uid))
        imported_rules += 1
    return {"confirmed": True, "importedEntries": imported, "importedRules": imported_rules,
            "errorEntries": len(errors), "errorRules": len(rule_errors),
            "errors": all_errors, "profileApplied": False}, None


MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "Ledger/1.0"

    def log_message(self, fmt, *args):
        # 访问日志按日轮转，记录隧道后的真实访客 IP
        try:
            day = datetime.now(BJT).strftime("%Y%m%d")
            line = "%s %s %s\n" % (
                datetime.now(BJT).isoformat(timespec="seconds"),
                self._client_ip(), fmt % args,
            )
            with open(os.path.join(LOGS, "access-%s.log" % day), "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        extra = extra or {}
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in extra:
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
                             "media-src 'self' blob:; "
                             "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY")
        if self.headers.get("X-Forwarded-Proto") == "https":
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _client_ip(self):
        # 经隧道进来时 peer 恒为 127.0.0.1，取 CF 真实访客 IP
        return (
            self.headers.get("CF-Connecting-IP")
            or (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            or self.client_address[0]
        )

    def _session_uid(self):
        m = re.search(r"(?:^|;\s*)%s=([^;]+)" % SESSION_COOKIE, self.headers.get("Cookie") or "")
        return check_session(m.group(1)) if m else None

    def _session_cookie(self, value, max_age):
        parts = [
            "%s=%s" % (SESSION_COOKIE, value), "Path=/", "HttpOnly", "SameSite=Lax",
            "Max-Age=%d" % max_age,
        ]
        if self.headers.get("X-Forwarded-Proto") == "https":
            parts.append("Secure")
        return "; ".join(parts)

    def _https_redirect(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host.endswith("zzurvanaes.info") and self.headers.get("X-Forwarded-Proto") == "http":
            self._send(308, "", extra={"Location": "https://" + host + self.path})
            return True
        return False

    def do_GET(self):
        if self._https_redirect():
            return
        path = urlparse(self.path).path
        if path == "/api/health":
            self._json(200, {"ok": True, "service": "ledger", "port": PORT})
            return
        if path == "/api/auth/me":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            profile = get_profile(uid)
            if profile is None:
                self._json(401, {"error": "账号不存在"})
                return
            self._json(200, profile)
            return
        if path == "/api/profile":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            self._json(200, get_profile(uid))
            return
        if path == "/api/currencies":
            self._json(200, {"currencies": CURRENCIES})
            return
        if path == "/api/entries/import/template":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["时间", "类型", "金额", "分类", "商家/地点", "支付方式", "标签", "报销状态", "备注"])
            w.writerow(["2026-01-05 12:30", "支出", "35.50", "餐饮", "示例商家", "微信", "午餐、出差", "无需报销", "示例行，导入前请替换"])
            body = b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")
            self._send(200, body, "text/csv; charset=utf-8", extra={
                "Content-Disposition": 'attachment; filename="ledger-import-template.csv"',
                "Cache-Control": "no-store",
            })
            return
        if path == "/api/recurring":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            run_recurring(uid)   # 打开页面时顺手补生成到期账目
            self._json(200, {"rules": list_recurring(uid)})
            return
        if path == "/api/trash":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            rows = list_trash(uid)
            self._json(200, {"entries": rows, "count": len(rows), "keepDays": TRASH_KEEP_DAYS})
            return
        if path == "/api/trends":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            q = parse_qs(urlparse(self.path).query)
            try:
                months = int((q.get("months") or ["12"])[0])
            except ValueError:
                self._json(400, {"error": "months 须为 1–%d 的整数" % MAX_TREND_MONTHS})
                return
            if not 1 <= months <= MAX_TREND_MONTHS:
                self._json(400, {"error": "months 须为 1–%d 的整数" % MAX_TREND_MONTHS})
                return
            cats = []
            for c in (q.get("cats") or [""])[0].split(","):
                c = clean_text(c)
                if not c:
                    continue
                if not 1 <= len(c) <= 12:
                    self._json(400, {"error": "分类名须为 1–12 个字符"})
                    return
                if c not in cats:
                    cats.append(c)
            if len(cats) > MAX_TREND_CATS:
                self._json(400, {"error": "最多同时对比 %d 个分类" % MAX_TREND_CATS})
                return
            self._json(200, build_trends(uid, months, cats))
            return
        if path == "/api/backup":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            data = build_backup(uid)
            day = datetime.now(BJT).strftime("%Y%m%d")
            self._send(200, json.dumps(data, ensure_ascii=False), extra={
                "Content-Disposition": 'attachment; filename="ledger-backup-%s.json"' % day,
                "Cache-Control": "no-store",
            })
            return
        if path == "/api/entries/export":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            q = parse_qs(urlparse(self.path).query)
            where, args, label, err = build_entry_filters(uid, q)
            if err:
                self._json(400, {"error": err})
                return
            body, truncated = export_entries_csv(uid, where, args, label)
            extra = {"Content-Disposition": 'attachment; filename="ledger-%s.csv"' % label.replace("~", "_"),
                     "Cache-Control": "no-store"}
            if truncated:
                extra["X-Export-Truncated"] = str(MAX_EXPORT_ROWS)
            self._send(200, body, "text/csv; charset=utf-8", extra=extra)
            return
        if path in ("/api/entries", "/api/stats", "/api/meta"):
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            q = parse_qs(urlparse(self.path).query)
            month = (q.get("month") or [datetime.now(BJT).strftime("%Y-%m")])[0]
            if not MONTH_RE.match(month):
                self._json(400, {"error": "月份格式须为 YYYY-MM"})
                return
            if path == "/api/meta":
                self._json(200, {"categories": user_categories(uid), "payMethods": PAY_METHODS,
                                 "categoryColors": category_color_map(uid),
                                 "categoryBudgets": get_profile(uid).get("categoryBudgets", {})})
                return
            if path == "/api/stats":
                self._json(200, month_stats(uid, month))
                return
            where, args, label, err = build_entry_filters(uid, q)
            if err:
                self._json(400, {"error": err})
                return
            try:
                page = max(1, int((q.get("page") or ["1"])[0]))
                page_size = min(100, max(1, int((q.get("pageSize") or ["20"])[0])))
            except ValueError:
                self._json(400, {"error": "分页参数无效"})
                return
            daily = (q.get("daily") or ["0"])[0] == "1"
            out = list_entries(uid, where, args, page, page_size, daily=daily)
            out["range"] = label
            self._json(200, out)
            return
        if path == "/api/tts/summary":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            q = parse_qs(urlparse(self.path).query)
            month = (q.get("month") or [datetime.now(BJT).strftime("%Y-%m")])[0]
            if not MONTH_RE.match(month):
                self._json(400, {"error": "月份格式须为 YYYY-MM"})
                return
            text, s = summary_text(uid, month)
            if (q.get("format") or [""])[0] == "text":
                self._json(200, {"month": month, "text": text})
                return
            top = s["byCategory"][0] if s["byCategory"] else None
            key = (uid, month, s["total"], s["count"], s["incomeTotal"],
                   top["category"] if top else None, top["total"] if top else 0)
            wav = _tts_cache.get(key)
            if wav is None:
                ip = self._client_ip()
                now = time.monotonic()
                if now - _last_tts.get(ip, 0) < TTS_COOLDOWN:
                    self._json(429, {"error": "请求太频繁，请稍候再试"})
                    return
                if not _tts_busy.acquire(blocking=False):
                    self._json(429, {"error": "语音合成忙碌，请稍候再试"})
                    return
                _last_tts[ip] = now
                try:
                    req = urllib.request.Request(
                        TTS_URL + "/tts", data=json.dumps({"text": text}).encode("utf-8"),
                        headers={"Content-Type": "application/json"})
                    with urllib.request.urlopen(req, timeout=180) as r:
                        wav = r.read()
                except Exception:
                    self._json(503, {"error": "语音服务暂不可用"})
                    return
                finally:
                    _tts_busy.release()
                if len(_tts_cache) >= 60:
                    _tts_cache.pop(next(iter(_tts_cache)))
                _tts_cache[key] = wav
            self._send(200, wav, "audio/wav")
            return
        if path == "/api/ai/status":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            self._json(200, {"model": VISION_MODEL, "mock": AI_MOCK,
                             "online": ollama_online(), "queued": _ai_queue.qsize()})
            return
        if path == "/api/uploads":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            self._json(200, {"uploads": list_uploads(uid)})
            return
        if path == "/api/drafts":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            status = (parse_qs(urlparse(self.path).query).get("status") or ["pending"])[0]
            if status not in ("pending", "confirmed", "discarded"):
                self._json(400, {"error": "无效的状态"})
                return
            self._json(200, {"drafts": list_drafts(uid, status)})
            return
        if path == "/api/alerts":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            q = parse_qs(urlparse(self.path).query)
            month = (q.get("month") or [datetime.now(BJT).strftime("%Y-%m")])[0]
            if not MONTH_RE.match(month):
                self._json(400, {"error": "月份格式须为 YYYY-MM"})
                return
            check_limit(uid, month)   # 打开页面时兜底检查一次（幂等）
            self._json(200, {"alerts": list_alerts(uid, month),
                             "catAlerts": list_cat_alerts(uid, month)})
            return
        if path == "/api/settlements":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            settle_due(uid)   # 查看列表时顺手补结算，保证月报及时
            self._json(200, {"settlements": list_settlements(uid)})
            return
        m_set_csv = re.fullmatch(r"/api/settlements/(\d{4}-\d{2})/export", path)
        if m_set_csv:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            month = m_set_csv.group(1)
            if month >= datetime.now(BJT).strftime("%Y-%m"):
                self._json(400, {"error": "该月尚未结束，暂不能导出月报"})
                return
            report = get_settlement(uid, month) or settle_month(uid, month)
            if report is None:
                self._json(404, {"error": "该月没有账目"})
                return
            self._send(200, report_csv(report), "text/csv; charset=utf-8", extra={
                "Content-Disposition": 'attachment; filename="ledger-report-%s.csv"' % month,
                "Cache-Control": "no-store",
            })
            return
        m_set = re.fullmatch(r"/api/settlements/(\d{4}-\d{2})", path)
        if m_set:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            month = m_set.group(1)
            if not MONTH_RE.match(month):
                self._json(400, {"error": "月份格式须为 YYYY-MM"})
                return
            if month >= datetime.now(BJT).strftime("%Y-%m"):
                self._json(400, {"error": "该月尚未结束，暂不能结算"})
                return
            report = get_settlement(uid, month) or settle_month(uid, month)
            if report is None:
                self._json(404, {"error": "该月没有账目"})
                return
            self._json(200, report)
            return
        m = re.fullmatch(r"/api/uploads/(\d+)/file", path)
        if m:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            with _db_lock, db() as conn:
                u = conn.execute("SELECT * FROM uploads WHERE id=? AND user_id=?",
                                 (int(m.group(1)), uid)).fetchone()
            if not u:
                self._json(404, {"error": "文件不存在"})
                return
            fp = os.path.join(UPLOAD_DIR, str(uid), u["stored_name"])
            if not os.path.isfile(fp):
                self._json(404, {"error": "文件不存在"})
                return
            with open(fp, "rb") as f:
                body = f.read()
            self._send(200, body, u["mime"], extra={
                "Cache-Control": "private, max-age=3600",
                "Content-Disposition": "inline",
            })
            return
        if path == "/":
            if self._session_uid() is not None:
                self._file("home.html")
            else:
                self._file("auth.html")
            return
        if path == "/profile":
            if self._session_uid() is None:
                self._send(302, "", extra={"Location": "/"})
                return
            self._file("profile.html")
            return
        if path == "/recognize":
            if self._session_uid() is None:
                self._send(302, "", extra={"Location": "/"})
                return
            self._file("upload.html")
            return
        if path == "/reports":
            if self._session_uid() is None:
                self._send(302, "", extra={"Location": "/"})
                return
            self._file("reports.html")
            return
        if path == "/ledger":
            if self._session_uid() is None:
                self._send(302, "", extra={"Location": "/"})
                return
            self._file("ledger.html")
            return
        if path == "/recurring":
            if self._session_uid() is None:
                self._send(302, "", extra={"Location": "/"})
                return
            self._file("recurring.html")
            return
        if path == "/trends":
            if self._session_uid() is None:
                self._send(302, "", extra={"Location": "/"})
                return
            self._file("trends.html")
            return
        if path == "/trash":
            if self._session_uid() is None:
                self._send(302, "", extra={"Location": "/"})
                return
            self._file("trash.html")
            return
        rel = path.lstrip("/")
        if rel.startswith("static/"):
            rel = rel[len("static/"):]
        self._file(rel)

    def do_POST(self):
        if self._https_redirect():
            return
        path = urlparse(self.path).path
        if path == "/api/uploads":
            self._handle_upload()
            return
        m_ack = re.fullmatch(r"/api/alerts/(\d+)/ack", path)
        if m_ack:
            # 知道了（收起横幅）无需请求体，先于 body 校验处理
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            if not ack_alert(uid, int(m_ack.group(1))):
                self._json(404, {"error": "提醒不存在"})
                return
            self._json(200, {"ok": True})
            return
        m_cat_ack = re.fullmatch(r"/api/alerts/cat/(\d+)/ack", path)
        if m_cat_ack:
            # 分类超支提醒「知道了」，无需请求体
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            if not ack_cat_alert(uid, int(m_cat_ack.group(1))):
                self._json(404, {"error": "提醒不存在"})
                return
            self._json(200, {"ok": True})
            return
        m_restore = re.fullmatch(r"/api/trash/(\d+)/restore", path)
        if m_restore:
            # 从回收站恢复，无需请求体
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            entry = restore_entry(uid, int(m_restore.group(1)))
            if entry is None:
                self._json(404, {"error": "回收站中没有该账目"})
                return
            self._json(200, {"ok": True, "entry": entry})
            return
        if path == "/api/backup/restore":
            # 备份恢复：请求体放宽到 8MB，先预览（confirm=false）再确认只增导入
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_BACKUP_BODY:
                # 先丢弃超长请求体再响应，避免未读数据导致连接重置
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                self._json(413, {"error": "请求体为空或超过 8MB"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._json(400, {"error": "JSON 解析失败"})
                return
            if not isinstance(payload, dict):
                self._json(400, {"error": "JSON 解析失败"})
                return
            result, err = restore_backup(uid, payload)
            if err:
                self._json(400, {"error": err})
                return
            self._json(200, dict(result, ok=True))
            return
        m_resettle = re.fullmatch(r"/api/settlements/(\d{4}-\d{2})/refresh", path)
        if m_resettle:
            # 重新结算无需请求体，先于 body 校验处理
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            month = m_resettle.group(1)
            if not MONTH_RE.match(month):
                self._json(400, {"error": "月份格式须为 YYYY-MM"})
                return
            if month >= datetime.now(BJT).strftime("%Y-%m"):
                self._json(400, {"error": "该月尚未结束，暂不能结算"})
                return
            report = settle_month(uid, month)
            if report is None:
                self._json(404, {"error": "该月没有账目"})
                return
            self._json(200, report)
            return
        m_disc = re.fullmatch(r"/api/drafts/(\d+)/discard", path)
        if m_disc:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            if not discard_draft(uid, int(m_disc.group(1))):
                self._json(404, {"error": "待确认条目不存在或已处理"})
                return
            self._json(200, {"ok": True})
            return
        if path == "/api/entries/import":
            # CSV 导入：请求体放宽到 2MB，先解析预览（confirm=false）再确认入账
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_IMPORT_BODY:
                # 先丢弃超长请求体再响应，避免未读数据导致连接重置
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                self._json(413, {"error": "请求体为空或超过 2MB"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._json(400, {"error": "JSON 解析失败"})
                return
            text = payload.get("csv")
            if not isinstance(text, str) or not text.strip():
                self._json(400, {"error": "csv 须为非空字符串"})
                return
            result, err = parse_import_csv(text)
            if err:
                self._json(400, {"error": err})
                return
            valid, errors = result["valid"], result["errors"]
            if not payload.get("confirm"):
                self._json(200, {"ok": True, "validCount": len(valid), "errorCount": len(errors),
                                 "preview": [import_preview_row(d) for d in valid[:10]],
                                 "errors": errors[:50]})
                return
            for d in valid:
                create_entry(uid, d, source="import")
            self._json(200, {"ok": True, "imported": len(valid), "skipped": len(errors),
                             "errors": errors[:50]})
            return
        m_conf = re.fullmatch(r"/api/drafts/(\d+)/confirm", path)
        known = {"/api/auth/register", "/api/auth/login", "/api/auth/logout",
                 "/api/auth/password", "/api/profile", "/api/entries",
                 "/api/entries/bulk", "/api/recurring"}
        if path not in known and not m_conf:
            self._json(404, {"error": "not found"})
            return
        if path == "/api/auth/logout":
            # 登出无需请求体，先于 body 校验处理
            self._send(200, json.dumps({"ok": True}),
                       extra={"Set-Cookie": self._session_cookie("", 0)})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 8192:
            self._json(413, {"error": "请求体为空或过大"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "JSON 解析失败"})
            return
        ip = self._client_ip()
        now = time.monotonic()
        if path == "/api/auth/register":
            username = clean_text(str(payload.get("username") or ""))
            password = str(payload.get("password") or "")
            nickname = clean_text(str(payload.get("nickname") or ""))
            if not USERNAME_RE.match(username):
                self._json(400, {"error": "用户名需为 2–20 位字母/数字/下划线/中文"})
                return
            if not 8 <= len(password) <= 64:
                self._json(400, {"error": "密码需为 8–64 位"})
                return
            if nickname and not 1 <= len(nickname) <= 16:
                self._json(400, {"error": "昵称需为 1–16 个字符"})
                return
            with _db_lock, db() as conn:
                dup = conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone()
            if dup:
                self._json(409, {"error": "该用户名已被注册，换一个或直接登入"})
                return
            if now - _last_register.get(ip, -1e9) < REGISTER_COOLDOWN:
                self._json(429, {"error": "注册太频繁啦，稍等几秒再试"})
                return
            _last_register[ip] = now
            data, err, code = register_user(username, password, nickname)
            if err:
                self._json(code, {"error": err})
                return
            self._send(200, json.dumps({"ok": True, "username": username}, ensure_ascii=False),
                       extra={"Set-Cookie": self._session_cookie(make_session(data["uid"]), SESSION_TTL)})
            return
        if path == "/api/auth/login":
            username = str(payload.get("username") or "").strip()
            password = str(payload.get("password") or "")
            data, err, code = login_user(username, password, ip)
            if err:
                self._json(code, {"error": err})
                return
            self._send(200, json.dumps({"ok": True, "username": data["username"]}, ensure_ascii=False),
                       extra={"Set-Cookie": self._session_cookie(make_session(data["uid"]), SESSION_TTL)})
            return
        if path == "/api/auth/password":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            old = str(payload.get("oldPassword") or "")
            new = str(payload.get("newPassword") or "")
            data, err, code = change_password(uid, old, new, ip)
            if err:
                self._json(code, {"error": err})
                return
            # 改密成功：旧会话已全部失效，清客户端 Cookie，前端引导重新登入
            self._send(200, json.dumps({"ok": True}),
                       extra={"Set-Cookie": self._session_cookie("", 0)})
            return
        if path == "/api/profile":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            data, err, code = update_profile(uid, payload)
            self._json(code, data if err is None else {"error": err})
            return
        if path == "/api/entries":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            data, err = validate_entry(payload, uid=uid)
            if err:
                self._json(400, {"error": err})
                return
            self._json(200, {"ok": True, "entry": create_entry(uid, data)})
            return
        if path == "/api/entries/bulk":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            data, err, code = bulk_entries(uid, payload)
            if err:
                self._json(code, {"error": err})
                return
            self._json(200, {"ok": True, "affected": data["affected"]})
            return
        if path == "/api/recurring":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            data, err = validate_recurring(payload)
            if err:
                self._json(400, {"error": err})
                return
            self._json(200, {"ok": True, "rule": create_recurring(uid, data)})
            return
        if m_conf:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            entry, err, code = confirm_draft(uid, int(m_conf.group(1)), payload)
            if err:
                self._json(code, {"error": err})
                return
            self._json(200, {"ok": True, "entry": entry})
            return

    def _handle_upload(self):
        uid = self._session_uid()
        if uid is None:
            self._json(401, {"error": "未登入"})
            return
        ctype = self.headers.get("Content-Type") or ""
        m = re.search(r'multipart/form-data;\s*boundary="?([^";]+)"?', ctype)
        if not m:
            self._json(400, {"error": "须为 multipart/form-data 上传"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_UPLOAD_BODY:
            self._json(413, {"error": "上传为空或超过 60MB"})
            return
        body = self.rfile.read(length)
        files = parse_multipart(body, m.group(1).encode())
        if not files:
            self._json(400, {"error": "未找到文件"})
            return
        if len(files) > MAX_FILES:
            self._json(400, {"error": "一次最多上传 10 个文件"})
            return
        saved, rejected = save_uploads(uid, files)
        if not saved:
            self._json(400, {"error": "没有可接收的文件", "rejected": rejected})
            return
        self._json(200, {"ok": True, "uploads": saved, "rejected": rejected})

    def _read_payload(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 8192:
            self._json(413, {"error": "请求体为空或过大"})
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "JSON 解析失败"})
            return None

    def do_PUT(self):
        if self._https_redirect():
            return
        path = urlparse(self.path).path
        mr = re.fullmatch(r"/api/recurring/(\d+)", path)
        if mr:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            payload = self._read_payload()
            if payload is None:
                return
            rule, err, code = update_recurring(uid, int(mr.group(1)), payload)
            if err:
                self._json(code, {"error": err})
                return
            self._json(200, {"ok": True, "rule": rule})
            return
        m = re.fullmatch(r"/api/entries/(\d+)", path)
        if not m:
            self._json(404, {"error": "not found"})
            return
        uid = self._session_uid()
        if uid is None:
            self._json(401, {"error": "未登入"})
            return
        payload = self._read_payload()
        if payload is None:
            return
        data, err = validate_entry(payload, uid=uid)
        if err:
            self._json(400, {"error": err})
            return
        entry = update_entry(uid, int(m.group(1)), data)
        if entry is None:
            self._json(404, {"error": "账目不存在"})
            return
        self._json(200, {"ok": True, "entry": entry})

    def do_DELETE(self):
        if self._https_redirect():
            return
        path = urlparse(self.path).path
        mu = re.fullmatch(r"/api/uploads/(\d+)", path)
        if mu:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            if not delete_upload(uid, int(mu.group(1))):
                self._json(404, {"error": "文件不存在"})
                return
            self._json(200, {"ok": True})
            return
        mr = re.fullmatch(r"/api/recurring/(\d+)", path)
        if mr:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            if not delete_recurring(uid, int(mr.group(1))):
                self._json(404, {"error": "周期规则不存在"})
                return
            self._json(200, {"ok": True})
            return
        mt = re.fullmatch(r"/api/trash/(\d+)", path)
        if mt:
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            if not purge_entry(uid, int(mt.group(1))):
                self._json(404, {"error": "回收站中没有该账目"})
                return
            self._json(200, {"ok": True})
            return
        if path == "/api/trash":
            uid = self._session_uid()
            if uid is None:
                self._json(401, {"error": "未登入"})
                return
            n = empty_trash(uid)
            self._json(200, {"ok": True, "purged": n})
            return
        m = re.fullmatch(r"/api/entries/(\d+)", path)
        if not m:
            self._json(404, {"error": "not found"})
            return
        uid = self._session_uid()
        if uid is None:
            self._json(401, {"error": "未登入"})
            return
        if not delete_entry(uid, int(m.group(1))):
            self._json(404, {"error": "账目不存在"})
            return
        self._json(200, {"ok": True})

    def _file(self, rel):
        full = os.path.normpath(os.path.join(STATIC, rel))
        if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
            self._json(404, {"error": "not found"})
            return
        ext = os.path.splitext(full)[1].lower()
        with open(full, "rb") as f:
            body = f.read()
        ctype = MIME.get(ext, "application/octet-stream")
        extra = {}
        if ext == ".html":
            # HTML 不缓存，但注入资源指纹 ?v= 让 js/css 命中长缓存
            body = body.replace(b"__V__", (ASSET_VER or "dev").encode())
        elif parse_qs(urlparse(self.path).query).get("v", [None])[0] == ASSET_VER:
            extra["Cache-Control"] = "public, max-age=31536000, immutable"
        if (len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "")
                and ctype.startswith(("text/", "application/javascript", "image/svg"))):
            body = gzip.compress(body, 6)
            extra["Content-Encoding"] = "gzip"
            extra["Vary"] = "Accept-Encoding"
        self._send(200, body, ctype, extra=extra)


def main():
    global SESSION_SECRET, ASSET_VER
    os.makedirs(LOGS, exist_ok=True)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    init_db()
    SESSION_SECRET = load_session_secret()
    ASSET_VER = compute_asset_ver()
    prune_old_logs()
    threading.Thread(target=prune_rate_tables, daemon=True).start()
    threading.Thread(target=ai_worker, daemon=True).start()
    threading.Thread(target=settlement_worker, daemon=True).start()
    threading.Thread(target=recurring_worker, daemon=True).start()
    threading.Thread(target=trash_worker, daemon=True).start()
    requeue_pending()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("ledger listening on 127.0.0.1:%d (assets v=%s, ai=%s%s)" % (
        PORT, ASSET_VER, VISION_MODEL, " [MOCK]" if AI_MOCK else ""), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()