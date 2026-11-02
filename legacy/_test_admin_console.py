# -*- coding: utf-8 -*-
"""本机管理控制台：token、who/accounts/ban/unban/passwd/kick/shutdown。"""
import os
import shutil
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server_config as SC

TMP = tempfile.mkdtemp(prefix="akatsuki_admin_")
SC.ONLINE = True
SC.DATA_DIR = TMP
SC.LOG_DIR = os.path.join(TMP, "logs")
SC.ADMIN_LOG_PATH = os.path.join(SC.LOG_DIR, "admin.log")
SC.ADMIN_HOST = "127.0.0.1"
SC.ADMIN_PORT = 22798
SC.ADMIN_TOKEN = "test-token-123"
SC.ADMIN_TOKEN_PATH = os.path.join(TMP, "admin.token")
SC.AUTH_ITERATIONS = 1000
os.makedirs(SC.LOG_DIR, exist_ok=True)

import accounts as A
import admin_console as AC

A.init_db(os.path.join(TMP, "accounts.sqlite3"))
A.create_account("Alice", b"Pass123", "1.1.1.1")

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


stop = threading.Event()
th = threading.Thread(target=AC.serve, args=(stop,), daemon=True)
th.start()
# 等监听就绪
for _ in range(30):
    try:
        s = socket.create_connection((SC.ADMIN_HOST, SC.ADMIN_PORT), timeout=0.5)
        s.close()
        break
    except OSError:
        time.sleep(0.1)


def call(cmd, token=SC.ADMIN_TOKEN):
    s = socket.create_connection((SC.ADMIN_HOST, SC.ADMIN_PORT), timeout=3)
    s.sendall((token + "\n" + cmd + "\n").encode("utf-8"))
    s.shutdown(socket.SHUT_WR)
    out = b""
    try:
        while True:
            b = s.recv(4096)
            if not b:
                break
            out += b
    except ConnectionResetError:
        pass
    s.close()
    return out.decode("utf-8", "replace")


# T1 错误 token
r = call("who", "wrong")
chk(r.startswith("ERROR unauthorized"), "T1 错误 token 拒绝")

# T2 who
r = call("who")
chk("无在线玩家" in r, "T2 who 空列表")

# T3 accounts
r = call("accounts")
chk("Alice" in r and "total=1" in r, "T3 accounts 列表")

# T4 ban / unban
r = call("ban Alice 测试封禁")
chk("banned Alice" in r and A.get_by_username("Alice").status == "banned",
    "T4 ban 生效")
r = call("unban Alice")
chk("unbanned Alice" in r and A.get_by_username("Alice").status == "active",
    "T4 unban 生效")

# T5 passwd
r = call("passwd Alice NewPass9")
chk("password changed" in r, "T5 passwd 回包")
_a, _e = A.authenticate_or_register("Alice", b"NewPass9", "1.1.1.1")
chk(_e == 0 and _a, "T5 新密码可登录")

# T6 kick 不在线
r = call("kick Alice")
chk("not online" in r, "T6 kick 不在线提示")

# T7 shutdown
r = call("shutdown")
chk("shutdown requested" in r and stop.is_set(), "T7 shutdown 触发 stop_event")
th.join(timeout=3)

print("ALL OK — 管理控制台" if not FAIL else "FAILED: %s" % FAIL)
A.close()
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
