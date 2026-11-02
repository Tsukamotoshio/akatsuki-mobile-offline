# -*- coding: utf-8 -*-
"""线上账号系统（SQLite + PBKDF2）。

设计要点：
- 用户名区分大小写（username_key = 显示名原样），显示名保留原样。
- 首次登录自动注册（客户端没有注册 UI；--selection 1 输入用户名/密码）。
- 密码只接受 ASCII：客户端 StackCore.SendLogin 用 Encoding.ASCII.GetBytes，
  非 ASCII 会被替换成 '?'，所以必须在服务端拒绝，避免“看似能输、实际变了”。
- 登录失败只能回 errno：16=ID/密码错误，5=服务器满/过载。
- 所有 SQL 参数化；密码/盐只在内存中出现，不写日志。
"""
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass

import server_config as SC


USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{4,20}$")
# 老账号仍允许 4 位密码登录；新账号/改密要求 AKATSUKI_PASSWORD_MIN_NEW
# （线上默认 8，离线默认 4，保持旧测试不变）。
PASSWORD_MIN = 4
PASSWORD_MIN_NEW = int(getattr(SC, "PASSWORD_MIN_NEW", 8 if SC.ONLINE else 4))
PASSWORD_MAX = 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    uid             TEXT PRIMARY KEY,
    username        TEXT NOT NULL,
    username_key    TEXT NOT NULL UNIQUE,
    pass_algo       TEXT NOT NULL,
    pass_iter       INTEGER NOT NULL,
    pass_salt       BLOB NOT NULL,
    pass_hash       BLOB NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active',
    ban_reason      TEXT,
    ban_until       INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    last_login_at   INTEGER,
    last_logout_at  INTEGER NOT NULL DEFAULT 0,
    last_ip         TEXT,
    login_count     INTEGER NOT NULL DEFAULT 0,
    failed_count    INTEGER NOT NULL DEFAULT 0,
    failed_first_at INTEGER NOT NULL DEFAULT 0,
    lock_until      INTEGER NOT NULL DEFAULT 0,
    pass_changed_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_accounts_username_key
    ON accounts(username_key);
CREATE TABLE IF NOT EXISTS auth_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           INTEGER NOT NULL,
    action       TEXT NOT NULL,
    username_key TEXT,
    ip           TEXT,
    ok           INTEGER NOT NULL DEFAULT 0,
    detail       TEXT
);
CREATE INDEX IF NOT EXISTS idx_auth_log_ip_ts
    ON auth_log(ip, ts);
"""

_LOCK = threading.RLock()
_AUTH_SEM = threading.BoundedSemaphore(max(1, SC.AUTH_CONCURRENCY))
_DB = None
_DB_PATH = None


class InvalidUsername(ValueError):
    pass


class InvalidPassword(ValueError):
    pass


class AccountExists(ValueError):
    pass


@dataclass(frozen=True)
class Account:
    uid: str
    username: str
    status: str
    created_at: int
    last_login_at: int
    last_ip: str
    login_count: int
    last_logout_at: int = 0
    ban_until: int = 0


# ---------------------------------------------------------------------------
# DB 基础设施
# ---------------------------------------------------------------------------

def _migrate_username_keys(db):
    """把旧库的 lower(username) 键改为大小写敏感的显示名。

    2026-11-02 用户要求：网页注册保留并区分大小写，客户端登录也按大小写
    精确匹配。旧库的 username_key 是 lower(username)，这里一次性改回原样。
    先写临时键，避免更新顺序撞 unique 索引。
    """
    rows = list(db.execute(
        "SELECT uid, username, username_key FROM accounts").fetchall())
    pending = []
    for row in rows:
        uid = str(row["uid"])
        name = str(row["username"] or "")
        key = str(row["username_key"] or "")
        if name and key != name:
            pending.append((uid, name))
    if not pending:
        return
    for uid, _name in pending:
        db.execute("UPDATE accounts SET username_key=? WHERE uid=?",
                   ("__case_mig__" + uid, uid))
    for uid, name in pending:
        db.execute("UPDATE accounts SET username_key=? WHERE uid=?",
                   (name, uid))
    db.commit()


def init_db(path=None):
    """初始化账号库；服务器启动/测试时调用一次。"""
    global _DB, _DB_PATH
    path = path or SC.ACCOUNTS_DB
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError:
            pass
    with _LOCK:
        if _DB is not None:
            try:
                _DB.close()
            except Exception:
                pass
            _DB = None
        db = sqlite3.connect(path, timeout=5, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA busy_timeout=5000")
        db.executescript(_SCHEMA)
        # 老库补列：封禁到期时间 + 最后下线时间。
        cols = {r[1] for r in db.execute("PRAGMA table_info(accounts)")}
        if "ban_until" not in cols:
            db.execute("ALTER TABLE accounts ADD COLUMN ban_until"
                       " INTEGER NOT NULL DEFAULT 0")
        if "last_logout_at" not in cols:
            db.execute("ALTER TABLE accounts ADD COLUMN last_logout_at"
                       " INTEGER NOT NULL DEFAULT 0")
        _migrate_username_keys(db)
        db.commit()
        # 只保留 7 天认证日志，避免无限增长。
        try:
            db.execute("DELETE FROM auth_log WHERE ts < ?",
                       (int(time.time()) - 7 * 86400,))
            db.commit()
        except Exception:
            pass
        _DB = db
        _DB_PATH = path
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path


def close():
    global _DB
    with _LOCK:
        if _DB is not None:
            try:
                _DB.close()
            except Exception:
                pass
            _DB = None


def _db():
    if _DB is None:
        raise RuntimeError("accounts.init_db() 尚未调用")
    return _DB


def db_path():
    return _DB_PATH


def _row_to_account(row):
    if row is None:
        return None
    return Account(
        uid=str(row["uid"]),
        username=str(row["username"]),
        status=str(row["status"]),
        created_at=int(row["created_at"] or 0),
        last_login_at=int(row["last_login_at"] or 0),
        last_ip=str(row["last_ip"] or ""),
        login_count=int(row["login_count"] or 0),
        last_logout_at=int(row["last_logout_at"] or 0),
        ban_until=int(row["ban_until"] or 0),
    )


# ---------------------------------------------------------------------------
# 输入校验 / 哈希
# ---------------------------------------------------------------------------

def normalize_username(raw):
    """返回 (显示名, 大小写敏感键)；非法抛 InvalidUsername。"""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    name = (raw or "").strip()
    if not USERNAME_RE.match(name):
        raise InvalidUsername(name)
    return name, name


def validate_password(raw, minimum=None):
    """客户端只发 ASCII；拒绝空/过短/过长/非可打印字符。

    minimum 默认 PASSWORD_MIN（老账号登录门槛），新账号请用
    validate_new_password。
    """
    if isinstance(raw, str):
        raw = raw.encode("ascii", "ignore")
    if not isinstance(raw, (bytes, bytearray)):
        return False
    raw = bytes(raw)
    low = PASSWORD_MIN if minimum is None else int(minimum)
    if not (low <= len(raw) <= PASSWORD_MAX):
        return False
    return all(0x21 <= b <= 0x7E for b in raw)


def validate_new_password(raw):
    return validate_password(raw, PASSWORD_MIN_NEW)


def _hash_password(password, salt, iterations):
    if isinstance(password, str):
        password = password.encode("ascii")
    return hashlib.pbkdf2_hmac(
        "sha256", bytes(password), bytes(salt), int(iterations),
        dklen=int(SC.AUTH_HASH_BYTES))


def _verify_row(row, password):
    try:
        calc = _hash_password(password, row["pass_salt"], int(row["pass_iter"]))
    except Exception:
        return False
    return hmac.compare_digest(calc, bytes(row["pass_hash"]))


# ---------------------------------------------------------------------------
# 审计日志
# ---------------------------------------------------------------------------

def _audit(action, username_key, ip, ok, detail=""):
    ts = int(time.time())
    try:
        _db().execute(
            "INSERT INTO auth_log(ts, action, username_key, ip, ok, detail)"
            " VALUES(?,?,?,?,?,?)",
            (ts, action, username_key or "", ip or "", 1 if ok else 0,
             detail[:200]))
        _db().commit()
    except Exception:
        pass
    try:
        os.makedirs(SC.LOG_DIR, exist_ok=True)
        rec = {"ts": ts, "action": action, "user": username_key or "",
               "ip": ip or "", "ok": bool(ok), "detail": detail[:200]}
        with io.open(SC.AUTH_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 失败锁定 / 注册限流
# ---------------------------------------------------------------------------

def _record_failure(username_key, now, ip):
    row = _db().execute(
        "SELECT failed_count, failed_first_at FROM accounts"
        " WHERE username_key=?", (username_key,)).fetchone()
    if row is None:
        return
    first = int(row["failed_first_at"] or 0)
    count = int(row["failed_count"] or 0)
    if now - first > SC.LOGIN_FAIL_WINDOW:
        first, count = now, 0
    count += 1
    lock_until = 0
    if count >= SC.LOGIN_FAIL_LIMIT:
        lock_until = now + SC.LOGIN_LOCK_SECONDS
    _db().execute(
        "UPDATE accounts SET failed_count=?, failed_first_at=?, lock_until=?,"
        " updated_at=? WHERE username_key=?",
        (count, first, lock_until, now, username_key))
    _db().commit()
    _audit("login_fail", username_key, ip, False,
           "count=%d lock=%d" % (count, lock_until))


def _record_success(uid, now, ip):
    _db().execute(
        "UPDATE accounts SET failed_count=0, failed_first_at=0, lock_until=0,"
        " ban_until=0, ban_reason='', last_login_at=?, last_ip=?,"
        " login_count=login_count+1, updated_at=? WHERE uid=?",
        (now, ip or "", now, uid))
    _db().commit()


def _registration_rate_limited(ip, now):
    if not ip or SC.REGISTER_PER_IP_HOURLY <= 0:
        return False
    try:
        n = _db().execute(
            "SELECT COUNT(*) FROM auth_log WHERE action='register'"
            " AND ip=? AND ts>=?", (ip, now - 3600)).fetchone()[0]
    except Exception:
        return False
    return int(n) >= int(SC.REGISTER_PER_IP_HOURLY)


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def _ban_state(row, now):
    """返回 (是否允许登录, 可能已自动解封的 row)。

    status=banned/locked 且 ban_until>0 时，到期自动恢复 active；
    ban_until=0 表示永久封禁。
    """
    if str(row["status"]) == "active":
        return True, row
    until = int(row["ban_until"] or 0)
    if until and until <= now:
        with _LOCK:
            _db().execute(
                "UPDATE accounts SET status='active', ban_until=0,"
                " ban_reason='', updated_at=? WHERE uid=?",
                (now, row["uid"]))
            _db().commit()
            fresh = _db().execute(
                "SELECT * FROM accounts WHERE uid=?", (row["uid"],)
            ).fetchone()
            _audit("unban", str(row["username_key"]), "", True,
                   "uid=%s expired" % row["uid"])
            return True, fresh
    return False, row


def authenticate_or_register(username, password, ip="", register=None):
    """认证或首次注册。

    返回 (Account|None, errno)
      errno 0  = 成功
      errno 16 = 用户名/密码错误、非法输入、封禁/锁定
      errno 5  = 注册限流/过载（客户端显示“服务器人数已达上限”）
    """
    try:
        display, key = normalize_username(username)
    except InvalidUsername:
        return None, 16
    if not validate_password(password):
        return None, 16

    now = int(time.time())
    with _LOCK:
        row = _db().execute(
            "SELECT * FROM accounts WHERE username_key=?", (key,)).fetchone()

    if row is not None:
        allowed, row = _ban_state(row, now)
        if not allowed:
            return None, 16
        if int(row["lock_until"] or 0) > now:
            return None, 16
        with _AUTH_SEM:
            ok = _verify_row(row, password)
        if not ok:
            with _LOCK:
                _record_failure(key, now, ip)
            return None, 16
        with _LOCK:
            _record_success(row["uid"], now, ip)
            fresh = _db().execute(
                "SELECT * FROM accounts WHERE uid=?", (row["uid"],)
            ).fetchone()
            _audit("login", key, ip, True, "uid=%s" % row["uid"])
            return _row_to_account(fresh), 0

    if register is None:
        register = SC.REGISTRATION_OPEN
    if not register:
        return None, 16
    # 新账号密码门槛（老账号已在上面的登录分支放行）。
    if not validate_new_password(password):
        return None, 16

    with _LOCK:
        if _registration_rate_limited(ip, now):
            _audit("register_denied", key, ip, False, "rate")
            return None, 5
        # 双检：并发注册时只有一个能插入。
        row = _db().execute(
            "SELECT * FROM accounts WHERE username_key=?", (key,)).fetchone()
        if row is not None:
            with _AUTH_SEM:
                ok = _verify_row(row, password)
            if not ok:
                _record_failure(key, now, ip)
                return None, 16
            _record_success(row["uid"], now, ip)
            _audit("login", key, ip, True, "uid=%s" % row["uid"])
            return _row_to_account(row), 0

        uid = "u" + secrets.token_hex(8)
        salt = os.urandom(max(8, int(SC.AUTH_SALT_BYTES)))
        with _AUTH_SEM:
            ph = _hash_password(password, salt, int(SC.AUTH_ITERATIONS))
        try:
            _db().execute(
                "INSERT INTO accounts(uid, username, username_key, pass_algo,"
                " pass_iter, pass_salt, pass_hash, status, created_at,"
                " updated_at, last_login_at, last_ip, login_count)"
                " VALUES(?,?,?,?,?,?,?,'active',?,?,?,?,1)",
                (uid, display, key, "pbkdf2_sha256", int(SC.AUTH_ITERATIONS),
                 salt, ph, now, now, now, ip or ""))
            _db().commit()
        except sqlite3.IntegrityError:
            # 极端竞态：另一个线程刚插入。按已有账号处理。
            row = _db().execute(
                "SELECT * FROM accounts WHERE username_key=?", (key,)
            ).fetchone()
            if row is None:
                return None, 16
            allowed, row = _ban_state(row, now)
            if not allowed or int(row["lock_until"] or 0) > now:
                return None, 16
            with _AUTH_SEM:
                ok = _verify_row(row, password)
            if not ok:
                _record_failure(key, now, ip)
                return None, 16
            _record_success(row["uid"], now, ip)
            return _row_to_account(row), 0
        _audit("register", key, ip, True, "uid=%s" % uid)
        _audit("login", key, ip, True, "uid=%s" % uid)
        return Account(uid=uid, username=display, status="active",
                       created_at=now, last_login_at=now, last_ip=ip or "",
                       login_count=1), 0


def create_account(username, password, ip="", uid=None):
    """管理台/导入用：显式建号，不受注册开关/限流影响。"""
    display, key = normalize_username(username)
    if not validate_new_password(password):
        raise InvalidPassword(username)
    now = int(time.time())
    uid = uid or ("u" + secrets.token_hex(8))
    salt = os.urandom(max(8, int(SC.AUTH_SALT_BYTES)))
    with _AUTH_SEM:
        ph = _hash_password(password, salt, int(SC.AUTH_ITERATIONS))
    with _LOCK:
        try:
            _db().execute(
                "INSERT INTO accounts(uid, username, username_key, pass_algo,"
                " pass_iter, pass_salt, pass_hash, status, created_at,"
                " updated_at, login_count) VALUES(?,?,?,?,?,?,?, 'active',?,?,0)",
                (uid, display, key, "pbkdf2_sha256", int(SC.AUTH_ITERATIONS),
                 salt, ph, now, now))
            _db().commit()
        except sqlite3.IntegrityError:
            raise AccountExists(username)
        _audit("create", key, ip, True, "uid=%s" % uid)
        return get(uid)


def set_password(uid, password):
    if not validate_new_password(password):
        raise InvalidPassword(uid)
    salt = os.urandom(max(8, int(SC.AUTH_SALT_BYTES)))
    with _AUTH_SEM:
        ph = _hash_password(password, salt, int(SC.AUTH_ITERATIONS))
    now = int(time.time())
    with _LOCK:
        _db().execute(
            "UPDATE accounts SET pass_salt=?, pass_hash=?, pass_iter=?,"
            " pass_changed_at=?, failed_count=0, failed_first_at=0,"
            " lock_until=0, updated_at=? WHERE uid=?",
            (salt, ph, int(SC.AUTH_ITERATIONS), now, now, uid))
        _db().commit()
        _audit("passwd", "", "", True, "uid=%s" % uid)


def set_status(uid, status, reason="", ban_until=0, days=0):
    if status not in ("active", "banned", "locked"):
        raise ValueError(status)
    until = int(ban_until or 0)
    if int(days or 0) > 0:
        until = int(time.time()) + int(days) * 86400
    if status == "active":
        until = 0
        reason = ""
    now = int(time.time())
    with _LOCK:
        _db().execute(
            "UPDATE accounts SET status=?, ban_reason=?, ban_until=?,"
            " updated_at=? WHERE uid=?",
            (status, reason or "", until, now, uid))
        _db().commit()
        _audit("status", "", "", True,
               "uid=%s status=%s until=%s reason=%s"
               % (uid, status, until, reason[:80]))


def mark_logout(uid, ts=None):
    """连接结束时记录最后下线时间（被新登录接管的旧连接不要调用）。"""
    uid = str(uid or "")
    if not uid:
        return False
    now = int(ts or time.time())
    with _LOCK:
        cur = _db().execute(
            "UPDATE accounts SET last_logout_at=?, updated_at=? WHERE uid=?",
            (now, now, uid))
        _db().commit()
        return cur.rowcount > 0


def rename_account(uid, new_username):
    """管理台：改用户名（大小写不敏感唯一）。存档按 uid，不受影响。"""
    display, key = normalize_username(new_username)
    now = int(time.time())
    with _LOCK:
        row = _db().execute(
            "SELECT * FROM accounts WHERE uid=?", (uid,)).fetchone()
        if row is None:
            raise KeyError(uid)
        other = _db().execute(
            "SELECT 1 FROM accounts WHERE username_key=? AND uid<>?",
            (key, uid)).fetchone()
        if other is not None:
            raise AccountExists(new_username)
        try:
            _db().execute(
                "UPDATE accounts SET username=?, username_key=?, updated_at=?"
                " WHERE uid=?", (display, key, now, uid))
            _db().commit()
        except sqlite3.IntegrityError:
            raise AccountExists(new_username)
        _audit("rename", "%s->%s" % (row["username_key"], key), "", True,
               "uid=%s" % uid)
        return get(uid)


def delete_account(uid):
    """管理台：删除账号行。存档由 save_store.archive_save 单独归档。"""
    with _LOCK:
        row = _db().execute(
            "SELECT * FROM accounts WHERE uid=?", (uid,)).fetchone()
        if row is None:
            raise KeyError(uid)
        _db().execute("DELETE FROM accounts WHERE uid=?", (uid,))
        _db().commit()
        _audit("delete", row["username_key"], "", True, "uid=%s" % uid)
        return _row_to_account(row)


def get(uid):
    with _LOCK:
        row = _db().execute(
            "SELECT * FROM accounts WHERE uid=?", (uid,)).fetchone()
        return _row_to_account(row)


def get_by_username(username):
    try:
        _display, key = normalize_username(username)
    except InvalidUsername:
        return None
    with _LOCK:
        row = _db().execute(
            "SELECT * FROM accounts WHERE username_key=?", (key,)).fetchone()
        return _row_to_account(row)


def list_accounts(limit=200):
    with _LOCK:
        rows = _db().execute(
            "SELECT * FROM accounts ORDER BY created_at DESC LIMIT ?",
            (int(limit),)).fetchall()
        return [_row_to_account(r) for r in rows]


def count():
    with _LOCK:
        return int(_db().execute("SELECT COUNT(*) FROM accounts").fetchone()[0])


def count_auth_actions(ip, since, actions=("create", "register")):
    """统计某 IP 在 since 之后的指定认证动作次数（网页注册限流用）。

    B2 拆分后网页端通过 account API 调用；本地模式直接查同一个库。
    """
    acts = tuple(str(a) for a in actions if a)
    if not ip or not acts:
        return 0
    placeholders = ",".join("?" for _ in acts)
    sql = ("SELECT COUNT(*) FROM auth_log WHERE action IN (%s)"
           " AND ip=? AND ts>=?" % placeholders)
    with _LOCK:
        return int(_db().execute(
            sql, tuple(acts) + (str(ip), int(since))).fetchone()[0])
