# -*- coding: utf-8 -*-
"""线上全服聊天：两个连接互见、发送者回声、1 条/秒限流、339 回放。"""
import json
import os
import sys
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server_config as SC

SC.ONLINE = True
import handlers as H


class FakeConn:
    def __init__(self, uid, name):
        self.account_uid = uid
        self.username = name
        self.logged_in = True
        self.closing = False
        self.state = {"player_uid": uid, "player_name": name}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# 用假 game_server 模块提供 ACTIVE_CONNS，避免拉起整个战斗服。
fake_gs = types.ModuleType("game_server")
fake_gs.ACTIVE_LOCK = threading.Lock()
fake_gs.log = lambda *a, **k: None
sys.modules["game_server"] = fake_gs

c1 = FakeConn("uAAAA", "Alice")
c2 = FakeConn("uBBBB", "Bobby")
fake_gs.ACTIVE_CONNS = [c1, c2]

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


# T1 Alice 发消息：自己回声 + Bobby 收到广播
H.h_chatroom(c1, [[338], [0]], [], [], [["你好"]])
chk(len(c1.pushes) == 1 and c1.pushes[-1][1] == [[769], []],
    "T1 发送者收到回声")
chk(len(c2.pushes) == 1 and c2.pushes[-1][1] == [[769], []],
    "T1 另一连接收到广播")
m1 = json.loads(c1.pushes[-1][3][0][0])
m2 = json.loads(c2.pushes[-1][3][0][0])
chk(m1 == m2 and m1["msg"] == "你好" and m1["uid"] == "uAAAA"
    and m1["name"] == "Alice", "T1 消息内容/账号 UID/名字正确")

# T2 1 秒内再发：限流，不新增推送
n1, n2 = len(c1.pushes), len(c2.pushes)
H.h_chatroom(c1, [[338], [0]], [], [], [["刷屏"]])
chk(len(c1.pushes) == n1 and len(c2.pushes) == n2, "T2 1 条/秒限流")

# T3 重置限流后第二条
c1.state["chat_last_sent"] = 0
H.h_chatroom(c1, [[338], [0]], [], [], [["第二条"]])
chk(len(c1.pushes) == n1 + 1 and len(c2.pushes) == n2 + 1,
    "T3 限流窗口后可再发")

# T4 Bobby 用 ts=第一条时间拉取：只回第二条
m1_time = m1["time"]
H.h_chatroom(c2, [[339], [m1_time]], [], [], [])
last = c2.pushes[-1]
chk(last[1] == [[769], []] and len(last[3][0]) == 1
    and json.loads(last[3][0][0])["msg"] == "第二条", "T4 339 按时间戳回放")

# T5 ts=0 拉取全部（本项目测试进程内 2 条）
H.h_chatroom(c2, [[339], [0]], [], [], [])
allmsgs = [json.loads(x) for x in c2.pushes[-1][3][0]]
chk(len(allmsgs) == 2 and allmsgs[-1]["msg"] == "第二条", "T5 339 历史回放")

# T6 空文本/超长
n1 = len(c1.pushes)
H.h_chatroom(c1, [[338], [0]], [], [], [["   "]])
chk(len(c1.pushes) == n1, "T6 空文本忽略")
c1.state["chat_last_sent"] = 0
H.h_chatroom(c1, [[338], [0]], [], [], [["x" * 300]])
sent = json.loads(c1.pushes[-1][3][0][0])
chk(len(sent["msg"]) == 200, "T6 超长截断到 200")

print("ALL OK — 全服聊天" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
