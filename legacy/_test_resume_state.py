# -*- coding: utf-8 -*-
"""断线续玩（resume_state）自测。

R1 snapshot：探索地状态 + 队伍 RoleData（HP/CP/EP）落进 resume_state；
R2 should_reconnect：在线服 + in_dungeon 才为真；
R3 on_reconnected：回 256，isReconnect=1，7 段 strings，队伍 HP 保留；
R4 离本 clear：resume_state / in_dungeon 清掉；
R5 离线服不触发（server_config.ONLINE=False）。
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server_config as SC
import resume_state as RS

HERE = os.path.dirname(os.path.abspath(__file__))


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


real = json.load(io.open(os.path.join(HERE, "save_state.json"),
                         encoding="utf-8"))
c = FakeConn(real)
c.state.update({
    "in_dungeon": True,
    "dungeon_instance": 108,
    "dungeon_section": 3201,
    "dungeon_floor_idx": 0,
    "dungeon_floor_key": "108:3201",
    "dungeon_floor_names": [],
    "role_hp": [1234, 2345],
    "role_hp_max": [3000, 4000],
    "cp": {0: 77, 1: 88},
    "role_ep": {0: 55, 1: 66},
})
d = RS.snapshot(c)
assert d and d["instance"] == 108 and d.get("team")
assert d["team"][0] and d["team"][0][0]["attribute"]["1"] == 1234.0
print("R1 OK：snapshot 带队伍 RoleData / 当前 HP")

SC.ONLINE = True
assert RS.should_reconnect(c)
print("R2 OK：在线服 + 探索地 -> 需要重连")

ok = RS.on_reconnected(c)
assert ok and c.pushes
mod, u32, s32, strings = c.pushes[-1]
assert s32[0][0] == 256 and s32[1][1] == 1
assert len(strings[0]) == 7
team = json.loads(strings[0][2])
assert team[0][0]["attribute"]["1"] == 1234.0
print("R3 OK：256 isReconnect=1 / 7 段载荷 / 队伍 HP 保留")

RS.clear(c)
assert "resume_state" not in c.state and "in_dungeon" not in c.state
print("R4 OK：离本清理")

c2 = FakeConn({"in_dungeon": True, "dungeon_instance": 108,
               "dungeon_section": 3201,
               "resume_state": {"in_dungeon": True, "instance": 108}})
SC.ONLINE = False
assert RS.should_reconnect(c2) is False
print("R5 OK：离线服不触发")

print("ALL OK — 断线续玩")
