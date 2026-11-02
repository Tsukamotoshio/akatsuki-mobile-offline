# -*- coding: utf-8 -*-
"""2026-10-27 用户第 4 条：飞行船通信室（panel_telegram）聊天室协议。

覆盖：
  T1 打开面板 305 → 561 搜索列表（NPC 房已删除 → 初始为空）
  T2 创建 273 → 529 + 扣 100000 米拉
  T3 按 ID 搜索 304 → 560
  T4 加入 275 → 531
  T5 成员列表 306 → 562 [1]
  T6 房间聊天 324 → 580
  T7 编辑 308 → 563
  T8 私聊 336 → 768
  T9 退出 278 → 534；解散 279 → 544
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quests as Q          # noqa: E402
Q.persist = lambda conn: None
import chatroom as CR       # noqa: E402
import handlers as H        # noqa: E402
import currency as CUR      # noqa: E402

TMP = os.path.join(HERE, "_tmp_chatroom_test.json")
try:
    os.unlink(TMP)
except OSError:
    pass
CR._STORE = TMP
CR._ROOMS.clear()
CR._MSGS.clear()
CR._LOADED[0] = False
CR._SEQ[0] = 0


class C:
    def __init__(self):
        self.state = {
            "player_name": "测试玩家", "player_uid": "uid-test-1",
            "player_lv": 99, "deploy": [62112], "team_sub": [],
            "role_lv": {"role-local-62112": {"lv": 40}},
            "currencies": {"16": [500000, 0]},
            "items": {},
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))

    def last(self, cmd):
        for p in reversed(self.pushes):
            if p[1] and int(p[1][0][0]) == int(cmd):
                return p
        return None


def send(c, cmd, args=(), strs=()):
    H.h_chatroom(c, [[cmd], list(args)], [], [],
                 [list(strs)] if strs else [[]])


try:
    # T0 旧档里残留的 NPC 房 → _load 迁移时删除
    CR._ROOMS["npc-room-1"] = {
        "rid": "npc-room-1", "uid": "room-npc-room-1", "name": "旧NPC房",
        "owner_uid": "robot01", "owner_name": "カイト", "type": 3, "tag": 1,
        "comment": "", "ad_text": "", "updatetime": 0, "ptype": 0, "pid": "",
        "members": {"robot01": CR._npc_member("robot01")}, "applys": {},
    }
    CR._save()
    CR._ROOMS.clear()
    CR._MSGS.clear()
    CR._LOADED[0] = False
    CR._load()
    assert "npc-room-1" not in CR._ROOMS, CR._ROOMS
    print("T0 OK：旧档 NPC 房间在 _load 时被清除")

    c = C()

    # T1 打开面板 → 搜索列表（2026-10-27 NPC 房间已删除 → 初始为空）
    send(c, 305, [0, 0])
    p = c.last(561)
    assert p and int(p[1][1][0]) == 0, p
    assert p[3][0] == [], p
    print("T1 OK：305 → 561 初始无房间（NPC 房已删除）")

    # T2 创建
    mira0 = CUR.get(c, 16)
    send(c, 273, [3, 1], ["我的房间", "测试用", "欢迎", ""])
    p = c.last(529)
    assert p, c.pushes[-3:]
    room = json.loads(p[3][0][0])
    assert room["name"] == "我的房间" and room["owner_name"] == "测试玩家", room
    assert CUR.get(c, 16) == mira0 - 100000, CUR.get(c, 16)
    rid, ruid = room["rid"], room["uid"]
    print("T2 OK：273 → 529 %s（米拉 -100000）" % rid)

    # T3 按 ID 搜索
    send(c, 304, [], [rid])
    p = c.last(560)
    assert p and json.loads(p[3][0][0])["rid"] == rid, p
    print("T3 OK：304 → 560")

    # T4 加入
    send(c, 275, [], [rid, ruid, ""])
    p = c.last(531)
    assert p and json.loads(p[3][0][0])["rid"] == rid, p
    print("T4 OK：275 → 531")

    # T5 成员列表（用 roomUID 查询，回包首项是 RID）
    send(c, 306, [], [ruid])
    p = c.last(562)
    assert p and int(p[1][1][0]) == 1 and p[3][0][0] == rid, p
    mem = [json.loads(x) for x in p[3][0][1:]]
    assert any(m["uid"] == "uid-test-1" for m in mem), mem
    print("T5 OK：306 → 562 成员 %s" % [m["playername"] for m in mem])

    # T6 房间聊天
    send(c, 324, [], [rid, "大家好"])
    p = c.last(580)
    assert p and p[3][0][:4] == [rid, "uid-test-1", "测试玩家", "大家好"], p
    print("T6 OK：324 → 580 %s" % p[3][0][3])

    # T7 编辑
    send(c, 308, [2], [rid, "新的介绍"])
    p = c.last(563)
    assert p and int(p[1][1][0]) == 2 and p[3][0] == [rid, "新的介绍"], p
    assert CR._ROOMS[rid]["ad_text"] == "新的介绍"
    print("T7 OK：308 → 563")

    # T8 私聊
    send(c, 336, [], ["悄悄话", "ミオ"])
    p = c.last(768)
    assert p and int(p[1][1][0]) == 0 and p[3][0] == ["ミオ", "", "悄悄话", ""], p
    print("T8 OK：336 → 768")

    # T9 退出（非房主）→ 534：手工放一个别人的房间
    CR._ROOMS["other-room"] = {
        "rid": "other-room", "uid": "other-room-uid", "name": "别人的房间",
        "owner_uid": "other-uid", "owner_name": "别人", "type": 3, "tag": 1,
        "comment": "", "ad_text": "", "updatetime": 0, "ptype": 0, "pid": "",
        "members": {"other-uid": CR._npc_member("other-uid")}, "applys": {},
    }
    send(c, 275, [], ["other-room", "other-room-uid", ""])
    send(c, 278, [], ["other-room"])
    assert c.last(534), c.pushes[-2:]
    # 房主退出 = 解散 → 544
    send(c, 278, [], [rid])
    assert c.last(544), c.pushes[-2:]
    assert rid not in CR._ROOMS
    print("T9 OK：278 → 534（非房主）/ 544（房主=解散）")
finally:
    try:
        os.unlink(TMP)
    except OSError:
        pass

print("ALL OK — 通信室聊天室协议")
