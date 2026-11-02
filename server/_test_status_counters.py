# -*- coding: utf-8 -*-
"""③⁷⁹n 状态计数器/属性面板自测（2026-10-18）。

用户实报（莉夏 62112，月光蝶）：
  * 图标上的数字整场不变，到期一下消失；
  * 数字比实际多 1（SPD 7 / 隐身 7 / 魔法無効 6 / 回避 5 / 微笑 4）；
  * 用观察看属性，放月光蝶前后完全没变化。

客户端反编译定案（UIStatusIcon.SetText）：
  EventCounterVisible → 显示 EventCounterCap − EventCounter（层数）
  否则 TickCounterCap − TickCounter（剩余回合）
服务器此前：初值 -1、从不推 515 Tick / 516 Event → 数字偏大且不动。

覆盖：
  C1 _status_data 初值必须是 0（以前 -1 → 显示多 1）
  C2 _add_attr_mod：516/[6,2,50] → STR +50%（百分比）
  C3 _attr_mods：pstatus + 被动参数都进 flat/pct
  C4 _status_tick：每回合 -1 推 515；到期推 514、不再推 515
  C5 戦闘不能回避（1058）：发动推 516；再獲得 → 514+513 复位
  C6 魔法攻撃無効（772）：发动推 516
  C7 微笑刷新：514+513 重挂（客户端 Append 对已存在 id 是 no-op）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B

UID = "role-local-62112"


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def msg_ids(c):
    out = []
    for _m, u32, s32, strs in c.pushes:
        if u32 and u32[0]:
            out.append((int(u32[0][0]), u32, s32, strs))
    return out


def count(c, cmd):
    return [x for x in msg_ids(c) if x[0] == cmd]


# C1 初值
d = B._status_data(12312, [7, 0, 0])
assert d["status"]["tick_counter"] == 0, d
assert d["status"]["event_counter"] == 0, d
print("C1 _status_data 初值 0（tick/event）OK")

# C2 属性修正解析
flat, pct = {}, {}
B._add_attr_mod(flat, pct, 516, [6, 2, 50])
assert pct.get(6) == 50 and not flat, (flat, pct)
B._add_attr_mod(flat, pct, 524, [6, 2, 50])
assert pct.get(10) == 50, (flat, pct)
B._add_attr_mod(flat, pct, 517, [6, 1, 20])
assert flat.get(6) == -20, (flat, pct)
print("C2 case 516/524/517 → STR%+50 / SPD%+50 / STR-20 平值 OK")

# C3 pstatus + 被动参数
c = FakeConn({"pstatus": {"0": [{"id": 514, "case": 516,
                                "params": [6, 2, 50], "left": 6}]},
              "passive_status_params": {(UID, 8109): [0, 2, 5]}})
old_unit = B._unit_uid
B._unit_uid = lambda conn, order: UID
flat, pct = B._attr_mods(c, 0)
assert pct.get(6) == 55, (flat, pct)          # 主动 50 + 被动 5
flat2, pct2 = B._attr_mods(c, 0, include_passive=False)
assert pct2.get(6) == 50, (flat2, pct2)
B._unit_uid = old_unit
print("C3 _attr_mods 主动+被动=55%，仅主动=50% OK")

# C4 回合 -1 → 515；到期 → 514
c = FakeConn({"pstatus": {"0": [
    {"id": 522, "case": 524, "params": [6, 2, 50], "left": 2},
    {"id": 11163, "case": 1049, "params": [6], "left": 1},
]}})
B._unit_uid = lambda conn, order: UID
B._sync_role_flags = lambda conn, order: None
B._sync_status_attrs = lambda conn, order: None
B._status_tick(c, 0)
t515 = count(c, 515)
t514 = count(c, 514)
assert len(t515) == 1 and t515[0][1] == [[515], [522]], c.pushes
assert len(t514) == 1 and t514[0][1] == [[514], [11163]], c.pushes
left = [it["id"] for it in c.state["pstatus"]["0"]]
assert left == [522], left
B._status_tick(c, 0)
assert [x for x in count(c, 515)][-1][1] == [[515], [522]]
assert not c.state.get("pstatus"), c.state
print("C4 回合 -1 推 515 / 到期推 514 OK")

# C5 戦闘不能回避：发动 516；再獲得 514+513
c = FakeConn({
    "role_hp": [10],
    "passive_fx": {"roles": {"0": {
        "survive_cap": 4, "survive_left": 4,
        "survive_add": 12309, "survive_params": [0, 0, 0, 0, 0, 0],
        "survive_reacquire": True}}},
    "pstatus": {},
})
B._unit_uid = lambda conn, order: UID
dmg, proc = B._apply_player_damage(c, 0, 50, magic=False, reacquire=False)
assert proc and dmg == 9 and c.state["role_hp"][0] == 1
assert len(count(c, 516)) == 1 and count(c, 516)[0][1] == [[516], [12309]], c.pushes
c.pushes[:] = []
dmg, proc = B._apply_player_damage(c, 0, 50, magic=False, reacquire=True)
assert proc
assert count(c, 514) and count(c, 514)[0][1] == [[514], [12309]], c.pushes
assert count(c, 513), c.pushes                    # 重挂复位
assert c.state["passive_fx"]["roles"]["0"]["survive_left"] == 4
print("C5 回避发动 516 / 再獲得 514+513 复位 OK")

# C6 魔法攻撃無効：发动推 516
c = FakeConn({
    "role_hp": [100],
    "passive_fx": {"roles": {"0": {
        "magic_null_cap": 5, "magic_null_left": 5,
        "magic_null_turns": 7, "magic_null_add": 12312}}},
    "pstatus": {},
})
B._unit_uid = lambda conn, order: UID
dmg, proc = B._apply_player_damage(c, 0, 50, magic=True)
assert dmg == 0 and len(count(c, 516)) == 1
assert count(c, 516)[0][1] == [[516], [12312]], c.pushes
assert c.state["passive_fx"]["roles"]["0"]["magic_null_left"] == 4
print("C6 魔法無効发动 516（剩余次数 5→4）OK")

# C7 微笑刷新：514+513 重挂
c = FakeConn({"pstatus": {}, "passive_fx": {"roles": {"0": {
    "smile_id": 12332, "smile_turns": 3}}}})
B.player_starter_roles = lambda conn: [62112]
B._unit_uid = lambda conn, order: UID
n = B._smile_apply(c, 0)
assert n == 1
cmds = [x[0] for x in msg_ids(c)]
assert 514 in cmds and 513 in cmds, c.pushes
assert cmds.index(514) < cmds.index(513), c.pushes
print("C7 微笑刷新 514→513 重挂（计数复位）OK")

print("ALL OK")
