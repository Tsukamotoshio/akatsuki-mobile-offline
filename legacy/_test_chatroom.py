# -*- coding: utf-8 -*-
"""聊天公屏：338 发送回声 / 339 轮询回放（反编译 PlayerChatRoom 协议）。

338 = public_msg：[GChatTimestamp] + [正文]；回包 769 = public_msg_list，
strings 桶每条一个 ChatMsgInfo JSON（uid/ptype/pid/msg/name/time/bbcode）。
339 = get_pmsg_list：[GChatTimestamp] → 回该时间之后的新消息（ts=0=全部）。
实机背景：338 此前完全没接 →"发聊天内容点送信没反应"（2026-10-16）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H  # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ① 发送 338 → 回声 769（ChatMsgInfo JSON，带名字/uid/time）
c = FakeConn({"player_name": "エステルヨシュア"})
H.h_chatroom(c, [[338], [0]], [], [], [["はろー"]])
mod, u32, s32, strings = c.pushes[-1]
assert u32 == [[769], []], u32
msg = json.loads(strings[0][0])
assert msg["msg"] == "はろー" and msg["name"] == "エステルヨシュア"
assert msg["uid"] == "uid-local-1" and msg["time"] > 0
assert len(c.state["chat_msgs"]) == 1

# ② 339 轮询 ts=0 → 回放全部历史
H.h_chatroom(c, [[339], [0]], [], [], [])
mod, u32, s32, strings = c.pushes[-1]
assert u32 == [[769], []]
assert len(strings[0]) == 1 and json.loads(strings[0][0])["msg"] == "はろー"

# ③ 339 轮询 ts=最新 → 空
ts = c.state["chat_msgs"][-1]["time"]
H.h_chatroom(c, [[339], [ts]], [], [], [])
assert c.pushes[-1][3] == [[]], c.pushes[-1]

# ④ 再发一条（同秒）→ time 严格递增；之后的 339 只回新的
H.h_chatroom(c, [[338], [ts]], [], [], [["二条目"]])
msg2 = json.loads(c.pushes[-1][3][0][0])
assert msg2["msg"] == "二条目"
assert msg2["time"] > ts, (msg2["time"], ts)
H.h_chatroom(c, [[339], [ts]], [], [], [])
assert len(c.pushes[-1][3][0]) == 1 and \
    json.loads(c.pushes[-1][3][0][0])["msg"] == "二条目"

# ⑤ 空文本不上账、不回包
n = len(c.state["chat_msgs"])
p = len(c.pushes)
H.h_chatroom(c, [[338], [0]], [], [], [[""]])
assert len(c.state["chat_msgs"]) == n and len(c.pushes) == p

print("ALL OK")
