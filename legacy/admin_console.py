# -*- coding: utf-8 -*-
"""本机管理控制台（只听 127.0.0.1，token 鉴权）。

协议：客户端先发一行 token，再发一行命令；服务端逐行回文本，最后关闭。

命令：
    who                       在线列表
    accounts [N]              账号列表（默认 50）
    kick <用户名/uid>
    ban <用户名/uid> [原因]
    unban <用户名/uid>
    passwd <用户名/uid> <新密码>
    save <用户名/uid>         立即落盘
    rename <用户名/uid> <新用户名>
    delete <用户名/uid> --yes  删除账号（存档归档，不直接销毁）
    copy-save <源> <目标>      复制存档（目标先备份，两边都必须离线）
    backups <用户名/uid> [N]  列出时间戳备份（新→旧）
    restore <用户名/uid> <备份文件名>  回档（要求账号离线）
    shutdown                  请求服务器优雅停机

远程运维请 SSH 到 VPS 后运行 tools/admin_cli.py；不要把 22799 暴露到公网。
"""
import hmac
import os
import secrets
import socket
import sqlite3
import threading
import time

import accounts as A
import save_store as SS
import server_config as SC
import sessions as S


def _admin_log(msg):
    try:
        os.makedirs(SC.LOG_DIR, exist_ok=True)
        with open(SC.ADMIN_LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def ensure_token():
    """环境变量优先；否则读/生成 data/admin.token（0600）。"""
    tok = (SC.ADMIN_TOKEN or "").strip()
    if tok:
        return tok
    try:
        with open(SC.ADMIN_TOKEN_PATH, encoding="utf-8") as f:
            tok = f.read().strip()
    except OSError:
        tok = ""
    if tok:
        return tok
    tok = secrets.token_hex(32)
    try:
        os.makedirs(os.path.dirname(SC.ADMIN_TOKEN_PATH), exist_ok=True)
        with open(SC.ADMIN_TOKEN_PATH, "w", encoding="utf-8") as f:
            f.write(tok + "\n")
        try:
            os.chmod(SC.ADMIN_TOKEN_PATH, 0o600)
        except OSError:
            pass
    except OSError as e:
        _admin_log("写入 admin token 失败：%s" % e)
    return tok


def _who():
    items = S.online()
    if not items:
        return ["(无在线玩家)"]
    out = ["uid\tuser\tidle\taddr"]
    for it in items:
        out.append("%s\t%s\t%s\t%s" % (
            it.get("uid"), it.get("username"), it.get("idle"),
            it.get("addr")))
    return out


def _resolve_account(name):
    """返回 Account 或 None。"""
    if not name:
        return None
    a = A.get(name)            # 先按 uid
    if a is not None:
        return a
    return A.get_by_username(name)


def _web_conn():
    path = str(getattr(SC, "WEB_DB", "") or "")
    if not path or not os.path.isfile(path):
        return None
    return sqlite3.connect(path, timeout=5)


def _web_forget_account(uid):
    """删号时清掉网页会话/网页封禁/邮箱占用，避免重新注册被堵。"""
    conn = None
    try:
        conn = _web_conn()
        if conn is None:
            return
        conn.execute("DELETE FROM web_emails WHERE uid=?", (str(uid),))
        conn.execute("DELETE FROM web_bans WHERE uid=?", (str(uid),))
        conn.execute("DELETE FROM sessions WHERE uid=?", (str(uid),))
        conn.commit()
    except Exception as e:
        _admin_log("清理网页账号数据失败 %s：%s" % (uid, e))
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _web_rename_account(uid, new_name):
    conn = None
    try:
        conn = _web_conn()
        if conn is None:
            return
        conn.execute("UPDATE sessions SET username=? WHERE uid=?",
                     (str(new_name), str(uid)))
        conn.commit()
    except Exception as e:
        _admin_log("同步网页会话用户名失败 %s：%s" % (uid, e))
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _redact_command(line):
    """不要把 passwd 的明文密码写进 admin.log。"""
    parts = (line or "").strip().split()
    if len(parts) >= 3 and parts[0].lower() == "passwd":
        return "passwd %s ***" % parts[1]
    return line


def _execute(line, stop_event):
    parts = (line or "").strip().split()
    if not parts:
        return ["空命令"]
    cmd = parts[0].lower()
    if cmd == "who":
        return _who()
    if cmd == "accounts":
        n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 50
        rows = A.list_accounts(n)
        out = ["uid\tuser\tstatus\tlast_login\tlogin_count"]
        for a in rows:
            out.append("%s\t%s\t%s\t%s\t%s" % (
                a.uid, a.username, a.status,
                a.last_login_at or "-", a.login_count))
        out.append("total=%d" % A.count())
        return out
    if cmd in ("kick", "ban", "unban", "save", "passwd"):
        if len(parts) < 2:
            return ["用法：%s <用户名/uid>" % cmd]
        acct = _resolve_account(parts[1])
        if acct is None:
            return ["账号不存在：%s" % parts[1]]
        if cmd == "kick":
            ok = S.kick(acct.uid, 6) or S.kick(acct.username, 6)
            _admin_log("kick %s/%s -> %s" % (acct.uid, acct.username, ok))
            return ["kick %s (%s)" % (acct.username, "ok" if ok else "not online")]
        if cmd == "ban":
            days = 0
            rest = parts[2:]
            if rest and rest[0].isdigit():
                days = max(0, int(rest[0]))
                rest = rest[1:]
            reason = " ".join(rest) or "admin"
            until = int(time.time()) + days * 86400 if days else 0
            A.set_status(acct.uid, "banned", reason, ban_until=until)
            S.kick(acct.uid, 5)
            _admin_log("ban %s/%s days=%s reason=%s"
                       % (acct.uid, acct.username, days, reason))
            return ["banned %s (%s, %s)"
                    % (acct.username, reason,
                       ("%d days" % days) if days else "permanent")]
        if cmd == "unban":
            A.set_status(acct.uid, "active")
            _admin_log("unban %s/%s" % (acct.uid, acct.username))
            return ["unbanned %s" % acct.username]
        if cmd == "passwd":
            if len(parts) < 3:
                return ["用法：passwd <用户名/uid> <新密码>"]
            try:
                A.set_password(acct.uid, parts[2].encode("ascii"))
            except Exception as e:
                return ["改密失败：%s" % e]
            _admin_log("passwd %s/%s" % (acct.uid, acct.username))
            return ["password changed for %s" % acct.username]
        if cmd == "save":
            conn = S.find(acct.uid)
            if conn is None:
                return ["not online：%s" % acct.username]
            try:
                import quests as Q
                Q.persist(conn)
                bp = SS.backup(conn, "admin")
                _admin_log("save %s/%s backup=%s"
                           % (acct.uid, acct.username, bp))
                return ["saved %s" % acct.username]
            except Exception as e:
                return ["save failed：%s" % e]
    if cmd == "rename":
        if len(parts) < 3:
            return ["用法：rename <用户名/uid> <新用户名>"]
        acct = _resolve_account(parts[1])
        if acct is None:
            return ["账号不存在：%s" % parts[1]]
        if S.find(acct.uid) is not None:
            S.kick(acct.uid, 6)
        try:
            new_acct = A.rename_account(acct.uid, parts[2])
        except A.InvalidUsername:
            return ["新用户名不合法：%s（4-20 位英文/数字/下划线）" % parts[2]]
        except A.AccountExists:
            return ["新用户名已被占用：%s" % parts[2]]
        except Exception as e:
            return ["改名失败：%s" % e]
        _web_rename_account(acct.uid, new_acct.username)
        _admin_log("rename %s/%s -> %s"
                   % (acct.uid, acct.username, new_acct.username))
        return ["renamed %s -> %s（如在线已踢下线，请用新用户名重登）"
                % (acct.username, new_acct.username)]
    if cmd == "delete":
        if len(parts) < 2:
            return ["用法：delete <用户名/uid> --yes"]
        if "--yes" not in parts[2:]:
            return ["delete 会删除账号（存档归档），确认请加 --yes"]
        acct = _resolve_account(parts[1])
        if acct is None:
            return ["账号不存在：%s" % parts[1]]
        if S.find(acct.uid) is not None:
            return ["账号在线，先 kick %s 再 delete" % acct.username]
        try:
            archived = SS.archive_save(acct.uid, "deleted")
        except Exception as e:
            return ["存档归档失败，未删除账号：%s" % e]
        try:
            A.delete_account(acct.uid)
        except Exception as e:
            return ["删除账号失败：%s" % e]
        _web_forget_account(acct.uid)
        _admin_log("delete %s/%s save=%s"
                   % (acct.uid, acct.username, archived or "none"))
        return ["deleted %s (%s)；存档归档：%s"
                % (acct.username, acct.uid, archived or "无存档")]
    if cmd == "copy-save":
        if len(parts) < 3:
            return ["用法：copy-save <源账号> <目标账号>"]
        src = _resolve_account(parts[1])
        dst = _resolve_account(parts[2])
        if src is None:
            return ["源账号不存在：%s" % parts[1]]
        if dst is None:
            return ["目标账号不存在：%s" % parts[2]]
        if src.uid == dst.uid:
            return ["源和目标不能是同一个账号"]
        if S.find(src.uid) is not None or S.find(dst.uid) is not None:
            return ["copy-save 要求两个账号都离线，先 kick"]
        try:
            path = SS.copy_save(src.uid, dst.uid, "admin_copy")
        except Exception as e:
            return ["复制存档失败：%s" % e]
        _admin_log("copy-save %s/%s -> %s/%s path=%s"
                   % (src.uid, src.username, dst.uid, dst.username, path))
        return ["copied save %s -> %s（目标原档已备份）"
                % (src.username, dst.username)]
    if cmd in ("backups", "restore"):
        if len(parts) < 2:
            return ["用法：%s <用户名/uid> [备份文件名]" % cmd]
        acct = _resolve_account(parts[1])
        if acct is None:
            return ["账号不存在：%s" % parts[1]]
        if cmd == "backups":
            n = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 30
            rows = SS.list_backups(acct.uid, n)
            if not rows:
                return ["(无时间戳备份) %s" % acct.username]
            out = ["file\tsize\ttime"]
            for name, size, mtime in rows:
                out.append("%s\t%d\t%s" % (
                    name, size, time.strftime("%Y-%m-%d %H:%M:%S",
                                              time.localtime(mtime))))
            return out
        # restore
        if len(parts) < 3:
            return ["用法：restore <用户名/uid> <备份文件名>（先 backups 查看）"]
        if S.find(acct.uid) is not None:
            return ["账号在线，先 kick %s 再回档" % acct.username]
        try:
            path = SS.restore_backup(acct.uid, parts[2])
            _admin_log("restore %s/%s <- %s"
                       % (acct.uid, acct.username, parts[2]))
            return ["restored %s -> %s" % (acct.username, path)]
        except Exception as e:
            return ["restore failed：%s" % e]
    if cmd == "shutdown":
        _admin_log("shutdown requested")
        if stop_event is not None:
            stop_event.set()
        return ["shutdown requested"]
    return ["未知命令：%s" % cmd]


def _client(conn, addr, token, stop_event):
    try:
        conn.settimeout(10)
        f = conn.makefile("rwb", buffering=0)
        first = f.readline(512).decode("utf-8", "replace").strip()
        if not hmac.compare_digest(first, token):
            f.write(b"ERROR unauthorized\n")
            _admin_log("未授权访问 %s" % (addr,))
            return
        line = f.readline(2048).decode("utf-8", "replace").strip()
        _admin_log("命令 %r from %s" % (_redact_command(line), addr))
        for out in _execute(line, stop_event):
            f.write((out + "\n").encode("utf-8"))
    except Exception as e:
        _admin_log("admin client error %s: %s" % (addr, e))
    finally:
        try:
            conn.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass


def serve(stop_event):
    token = ensure_token()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((SC.ADMIN_HOST, SC.ADMIN_PORT))
        srv.listen(8)
    except OSError as e:
        _admin_log("管理控制台监听失败 %s:%s：%s"
                   % (SC.ADMIN_HOST, SC.ADMIN_PORT, e))
        return
    srv.settimeout(1.0)
    _admin_log("管理控制台监听 %s:%s" % (SC.ADMIN_HOST, SC.ADMIN_PORT))
    while not stop_event.is_set():
        try:
            c, a = srv.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(target=_client, args=(c, a, token, stop_event),
                         daemon=True).start()
    try:
        srv.close()
    except OSError:
        pass
