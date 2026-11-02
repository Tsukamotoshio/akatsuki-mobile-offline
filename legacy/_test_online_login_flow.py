# -*- coding: utf-8 -*-
"""线上登录流程：注册/错误密码/并发登录/僵尸接管。"""
import io
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server_config as SC

TMP = tempfile.mkdtemp(prefix="akatsuki_login_")
SC.ONLINE = True
SC.HOST = "127.0.0.1"
SC.PORTS = [22710]
SC.DATA_DIR = TMP
SC.SAVE_DIR = os.path.join(TMP, "saves")
SC.BACKUP_DIR = os.path.join(TMP, "backups")
SC.WORLD_DIR = os.path.join(TMP, "world")
SC.ACCOUNTS_DB = os.path.join(TMP, "accounts.sqlite3")
SC.LOG_DIR = os.path.join(TMP, "logs")
SC.LOG_PATH = os.path.join(SC.LOG_DIR, "game_server.log")
SC.RPC_LOG_PATH = os.path.join(SC.LOG_DIR, "rpc_received.log")
SC.TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "save_state.fresh_newgame_template.json")
SC.AUTH_ITERATIONS = 1000
SC.RPC_LOG = False
SC.ENABLE_FILE_TRIGGERS = False

os.makedirs(SC.LOG_DIR, exist_ok=True)
import accounts as A
import sessions as S
import save_store as SS
import titan as T
import quests as Q
import game_server as GS

A.init_db(SC.ACCOUNTS_DB)
FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class Sock:
    def __init__(self):
        self.closed = False

    def sendall(self, _b):
        pass

    def shutdown(self, _how):
        pass

    def close(self):
        self.closed = True


def mkconn(ip="1.2.3.4", port=5000):
    c = GS.Conn(Sock(), (ip, port))
    c.sent = []
    c.send = lambda m, b: c.sent.append((m, b))
    return c


def reply_of(body):
    f = T.parse_message(body)
    inner = T.parse_message(f[12][0][1])
    success = inner.get(1, [(0, 0)])[0][1]
    errno = inner.get(2, [(0, 0)])[0][1]
    return int(success), int(errno)


def login(c, user, pwd):
    c._login_online({"username": user, "password": pwd, "json_data": ""})
    for m, b in c.sent:
        if m == T.MSG_LOGIN:
            return reply_of(b)
    return None


# T1 首次注册 + 进游戏
c1 = mkconn()
ok, err = login(c1, "Alice", b"Pass123")
chk(ok == 1 and err == 0, "T1 首次登录成功")
chk(c1.logged_in and c1.account_uid and c1.state.get("player_name") == "Alice",
    "T1 绑定账号/玩家名")
p = SS.save_path(c1)
chk(os.path.exists(p), "T1 生成独立存档")
with io.open(p, encoding="utf-8") as f:
    d = json.load(f)
chk(d.get("player_name") == "Alice", "T1 初始存档落盘")

# T2 大小写严格匹配（2026-11-02 用户要求）：关注册，避免 alice 被当成新号
SC.REGISTRATION_OPEN = False
c2 = mkconn("5.6.7.8", 5001)
ok, err = login(c2, "alice", b"Pass123")
chk(ok == 0 and err == 16 and not c2.logged_in, "T2 大小写不同 -> 16")
SC.REGISTRATION_OPEN = True

# T2b 错误密码（精确大小写）
c2b = mkconn("5.6.7.8", 5004)
ok, err = login(c2b, "Alice", b"Wrong123")
chk(ok == 0 and err == 16 and not c2b.logged_in, "T2b 错误密码 -> 16")
chk(not c2b.sock.closed, "T2b 登录失败不立即断线（客户端才能显示 104）")

# T3 同账号并发登录：旧连接活跃 -> 新连接 4
c3 = mkconn("5.6.7.8", 5002)
ok, err = login(c3, "Alice", b"Pass123")
chk(ok == 0 and err == 4 and not c3.logged_in, "T3 活跃重复登录 -> 4")
chk(S.find("Alice") is c1, "T3 旧连接仍是当前会话")

# T3b 大小写不同是另一个账号：不能命中 Alice 的会话
c3b = mkconn("5.6.7.8", 5005)
ok, err = login(c3b, "alice", b"Lower123")
chk(ok == 1 and err == 0 and c3b.logged_in, "T3b 小写账号可独立登录")
chk(S.find("alice") is c3b and S.find("Alice") is c1,
    "T3b 会话按大小写精确匹配")

# T4 旧连接 100 秒无心跳 -> 僵尸接管
c1.last_recv = time.time() - 100
c4 = mkconn("5.6.7.8", 5003)
ok, err = login(c4, "Alice", b"Pass123")
chk(ok == 1 and err == 0 and c4.logged_in, "T4 僵尸连接被接管")
chk(bool(c1.closing), "T4 旧连接标记 closing")
chk(S.find("Alice") is c4, "T4 新连接成为当前会话")

# T4b 被接管的旧连接不能回写新会话存档
c1.state["player_name"] = "OLD"
chk(c1.flush_save() is False, "T4b 旧连接禁止回写")
c4.state["player_name"] = "NEW"
chk(c4.flush_save() is True, "T4b 新连接可落盘")
with io.open(SS.save_path(c4), encoding="utf-8") as f:
    _d4 = json.load(f)
chk(_d4.get("player_name") == "NEW", "T4b 存档未被旧连接覆盖")

# T5 维护：清理
S.unregister(c4)
S.unregister(c3b)
S.unregister(c2b)
S.unregister(c2)
S.unregister(c3)
S.unregister(c1)
GS.ACTIVE_CONNS.clear()
chk(S.count() == 0, "T5 会话清理")

# T6 离线模式仍走旧逻辑（临时 SAVE_PATH，绝不碰在线存档）
SC.ONLINE = False
SC.LEGACY_SAVE_PATH = os.path.join(TMP, "legacy.json")
Q.SAVE_PATH = SC.LEGACY_SAVE_PATH
with io.open(Q.SAVE_PATH, "w", encoding="utf-8") as f:
    json.dump({"quests": {}, "player_name": "Offline"}, f)
c5 = mkconn()
c5._login_offline({"username": "localtest", "password": b"",
                   "json_data": ""})
chk(c5.logged_in and c5.account_uid is None, "T6 离线登录成功且无账号绑定")
_login_bodies = [b for m, b in c5.sent if m == T.MSG_LOGIN]
ok5, err5 = reply_of(_login_bodies[-1])
chk(ok5 == 1 and err5 == 0, "T6 离线登录回包 success=True")
chk(c5.state.get("player_name") == "Offline", "T6 离线恢复全局档")

print("ALL OK — 线上登录流程" if not FAIL else "FAILED: %s" % FAIL)
A.close()
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
