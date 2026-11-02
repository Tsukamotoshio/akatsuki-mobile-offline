# -*- coding: utf-8 -*-
"""在线会话注册表。

- 一个账号同一时间只允许一个“活跃”连接；
- 新登录遇到旧连接：旧连接 45 秒内有心跳（未 closing）→ 拒绝新登录 errno=4；
  旧连接超过 45 秒无数据 → 视为僵尸，踢掉并允许新登录；
- reaper 每 10 秒清理超过 90 秒无数据的连接；
- 锁内只做字典操作；踢人/落盘在锁外执行，避免死锁。
"""
import threading
import time

import server_config as SC


_lock = threading.RLock()
_by_uid = {}
_by_conn = {}          # id(conn) -> uid


def _mark_logout(uid):
    """会话真正结束时记录最后下线时间（账号被新连接接管时不调用）。"""
    if not uid:
        return
    try:
        import accounts as A
        A.mark_logout(uid)
    except Exception:
        pass


def register(conn, account):
    """返回 (ok, errno)。errno 4 = 同账号并发登录。"""
    uid = str(account.uid)
    now = time.time()
    to_kick = None
    with _lock:
        old = _by_uid.get(uid)
        if old is not None and old is not conn:
            age = now - float(getattr(old, "last_recv", 0) or 0)
            if not bool(getattr(old, "closing", False)) \
                    and age < SC.STALE_SESSION_SECONDS:
                return False, 4
            _by_uid.pop(uid, None)
            _by_conn.pop(id(old), None)
            try:
                old.session_epoch = int(getattr(old, "session_epoch", 0)) + 1
            except Exception:
                pass
            try:
                old.closing = True
            except Exception:
                pass
            to_kick = old
        _by_uid[uid] = conn
        _by_conn[id(conn)] = uid
        try:
            conn.session_epoch = int(getattr(conn, "session_epoch", 0)) + 1
        except Exception:
            pass
    if to_kick is not None:
        try:
            to_kick.kick(6)          # LogoutReason.AccKicked
        except Exception:
            pass
    return True, 0


def unregister(conn):
    with _lock:
        uid = _by_conn.pop(id(conn), None)
        current = uid is not None and _by_uid.get(uid) is conn
        if current:
            _by_uid.pop(uid, None)
    if current:
        _mark_logout(uid)
    return uid


def is_current(conn):
    uid = getattr(conn, "account_uid", None)
    if not uid:
        try:
            uid = conn.state.get("account_uid")
        except Exception:
            uid = None
    if not uid:
        return False
    with _lock:
        return _by_uid.get(str(uid)) is conn


def find(name_or_uid):
    key = str(name_or_uid or "").strip()
    if not key:
        return None
    with _lock:
        c = _by_uid.get(key)
        if c is not None:
            return c
        # 2026-11-02：账号名区分大小写，Alice 与 alice 可以是两个独立账号，
        # 不能再用 lower() 兜底匹配（会把并发/僵尸接管判到另一个号上）。
        for uid, conn in _by_uid.items():
            if str(getattr(conn, "username", "") or "") == key:
                return conn
    return None


def online():
    now = time.time()
    with _lock:
        items = list(_by_uid.items())
    out = []
    for uid, conn in items:
        addr = getattr(conn, "addr", None)
        try:
            ip = conn.client_ip()
            if ip:
                port = getattr(conn, "real_port", 0) or (
                    addr[1] if addr else 0)
                addr = (ip, port)
        except Exception:
            pass
        out.append({
            "uid": uid,
            "username": str(getattr(conn, "username", "") or ""),
            "addr": addr,
            "idle": round(now - float(getattr(conn, "last_recv", 0) or 0), 1),
        })
    return out


def count():
    with _lock:
        return len(_by_uid)


def kick(uid_or_name, reason=6):
    """管理员/系统踢人。返回是否找到。"""
    conn = find(uid_or_name)
    if conn is None:
        return False
    uid = None
    with _lock:
        for k, c in list(_by_uid.items()):
            if c is conn:
                uid = k
                _by_uid.pop(k, None)
                _by_conn.pop(id(c), None)
                break
        try:
            conn.closing = True
            conn.session_epoch = int(getattr(conn, "session_epoch", 0)) + 1
        except Exception:
            pass
    if uid is not None:
        _mark_logout(uid)
    try:
        conn.kick(reason)
    except Exception:
        pass
    return uid is not None


def reap_once(max_idle=None):
    """关闭长时间无心跳的连接；返回被踢的数量。"""
    max_idle = max_idle or max(90, SC.STALE_SESSION_SECONDS * 2)
    now = time.time()
    victims = []
    with _lock:
        for uid, conn in list(_by_uid.items()):
            idle = now - float(getattr(conn, "last_recv", 0) or 0)
            if idle > max_idle:
                _by_uid.pop(uid, None)
                _by_conn.pop(id(conn), None)
                try:
                    conn.closing = True
                    conn.session_epoch = int(getattr(conn, "session_epoch", 0)) + 1
                except Exception:
                    pass
                victims.append((uid, conn))
    for _uid, conn in victims:
        _mark_logout(_uid)
        try:
            conn.kick(7)          # LogoutReason.SessionIdleTimeout
        except Exception:
            pass
    return len(victims)


def reap_loop(stop_event):
    while not stop_event.is_set():
        try:
            reap_once()
        except Exception:
            pass
        stop_event.wait(SC.REAP_INTERVAL)


def shutdown_all(reason=2):
    """服务器停机：先让每个连接落盘，再通知下线并清空注册表。"""
    with _lock:
        pairs = list(_by_uid.items())
    items = [conn for _uid, conn in pairs]
    # 此时 _by_uid 还在，flush_save 的 is_current 检查会通过。
    for conn in items:
        try:
            conn.flush_save()
        except Exception:
            pass
    with _lock:
        _by_uid.clear()
        _by_conn.clear()
        for conn in items:
            try:
                conn.closing = True
            except Exception:
                pass
    for uid, _conn in pairs:
        _mark_logout(uid)
    for conn in items:
        try:
            conn.kick(reason)     # LogoutReason.ServerInShutdown (2)
        except Exception:
            pass
    return len(items)
