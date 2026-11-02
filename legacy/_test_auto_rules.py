# -*- coding: utf-8 -*-
"""自动战斗简单规则自测（2026-11-02 用户口径）。

R1 STR > ATS → 战技 100%；没有可用战技（CP 不足）→ 普攻
R2 ATS > STR → 战技 50% / 魔法 50%；对应类别不可用时回退另一类
R3 自动战技走手动同一套执行：扣 CP、命中、推 203+225+226
R4 自动魔法先推 205 咏唱；下一回合待发动账本自动发 101 结算伤害
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def has_cmd(c, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in c.pushes)


def make_battle(deploy):
    c = FakeConn({"deploy": list(deploy)})
    B.run_auto_battle(c, {"roles": [100128], "uids": ["t"], "group": 1,
                          "lv": 1, "spds": [20.0], "hps": [100000.0],
                          "atk": 9301, "atk_list": [9301]})
    n = max(4, len(deploy))
    c.state["role_hp"] = [5000] * n
    c.state["role_hp_max"] = [5000] * n
    c.state["role_ep"] = [1000] * n
    c.state["role_ep_max"] = [1000] * n
    c.state["mob_hp"] = [100000.0]
    c.state["passive_fx"] = {}
    c.state["pstatus"] = {}
    c.state["role_cp"] = [200] * n
    efo = B.enemy_first_order(c)
    c.state["atb"] = [[0, 100, 0, 0], [efo, 10, 90, 1]]
    ep = B._enemy_pos(c, efo)
    c.state["player_pos_by_order"] = {"0": (ep[0], max(0, ep[1] - 1))}
    c.state["player_pos"] = (ep[0], max(0, ep[1] - 1))
    c.pushes.clear()
    return c


# ---- R1/R2 选择规则（不依赖真实存档） --------------------------------
class ChoiceConn:
    state = {}


orig_hit = B._hit_attr
orig_crafts = B._auto_usable_crafts
orig_arts = B._auto_usable_arts
try:
    B._hit_attr = lambda conn, order, attr: 100 if int(attr) == 6 else 50
    B._auto_usable_crafts = lambda conn, order: [11, 12]
    B._auto_usable_arts = lambda conn, order: [21]
    assert B._auto_choose_action(ChoiceConn(), 0)[0] == "craft"
    B._auto_usable_crafts = lambda conn, order: []
    assert B._auto_choose_action(ChoiceConn(), 0)[0] == "normal"
    print("R1 OK：STR>ATS → 有战技必战技；CP 不足 → 普攻")

    B._hit_attr = lambda conn, order, attr: 50 if int(attr) == 6 else 100
    B._auto_usable_crafts = lambda conn, order: [11]
    B._auto_usable_arts = lambda conn, order: [21]
    import random
    _orig_random = random.random
    try:
        random.random = lambda: 0.1
        assert B._auto_choose_action(ChoiceConn(), 0)[0] == "craft"
        random.random = lambda: 0.9
        assert B._auto_choose_action(ChoiceConn(), 0)[0] == "art"
        B._auto_usable_arts = lambda conn, order: []
        random.random = lambda: 0.9
        assert B._auto_choose_action(ChoiceConn(), 0)[0] == "craft"
    finally:
        random.random = _orig_random
    print("R2 OK：ATS>STR → 50% 战技 / 50% 魔法；魔法不可用时回退战技")
finally:
    B._hit_attr = orig_hit
    B._auto_usable_crafts = orig_crafts
    B._auto_usable_arts = orig_arts


# ---- R5 CP 阈值（所有角色优先于 STR/ATS 规则） ----------------------
orig_scrafts = B._auto_usable_scrafts
try:
    B._auto_usable_scrafts = lambda conn, order: [31]
    B._auto_usable_crafts = lambda conn, order: [11]
    B._auto_usable_arts = lambda conn, order: [21]
    for cp, kind in ((200, "scraft"), (100, "scraft"), (99, "normal"),
                     (95, "normal"), (90, "normal"), (89, "craft")):
        ChoiceConn.state = {"cp": {0: cp}}
        got = B._auto_choose_action(ChoiceConn(), 0)[0]
        assert got == kind, (cp, got, kind)
    print("R5 OK：CP>=100 → S技；90-99 → 普攻；<90 → STR/ATS 规则")
finally:
    B._auto_usable_scrafts = orig_scrafts
    B._auto_usable_crafts = orig_crafts
    B._auto_usable_arts = orig_arts
    ChoiceConn.state = {}


# ---- R3 自动战技执行 ------------------------------------------------
c = make_battle([1106])
cp0 = B._cp_get(c, 0)
orig_choose = B._auto_choose_action
B._auto_choose_action = lambda conn, order: ("craft", 121211)
try:
    assert B.on_action_request(c, [2])
finally:
    B._auto_choose_action = orig_choose
assert has_cmd(c, B.C2_ATTACK), c.pushes
assert int(c.state["mob_hp"][0]) < 100000
_skill_payload = "".join(
    str(s) for _m, _u, _s, strs in c.pushes for row in (strs or [])
    for s in row)
assert '"skill":121211' in _skill_payload, _skill_payload
assert '"cost_update"' in _skill_payload, _skill_payload
print("R3 OK：自动战技执行（CP %s→%s，敌人 HP %s）"
      % (cp0, B._cp_get(c, 0), c.state["mob_hp"][0]))


# ---- R4 自动魔法：205 咏唱 → 下一回合 101 结算 ----------------------
c = make_battle([1106])
orig_choose = B._auto_choose_action
B._auto_choose_action = lambda conn, order: ("art", 100)
try:
    assert B.on_action_request(c, [2])
finally:
    B._auto_choose_action = orig_choose
assert has_cmd(c, B.C2_SPELL), c.pushes
assert not has_cmd(c, B.C2_ATTACK)
assert B._spelling_get(c, 0), B._spelling_get(c, 0)
efo = B.enemy_first_order(c)
c.state["atb"] = [[0, 0, 0, 0], [efo, 10, 100, 1]]
c.pushes.clear()
assert B.on_action_request(c, [2])
assert has_cmd(c, B.C2_ATTACK), c.pushes
assert int(c.state["mob_hp"][0]) < 100000
assert not B._spelling_get(c, 0)
print("R4 OK：自动魔法 205 咏唱 → 下一回合发动 101 伤害 %s"
      % (100000 - int(c.state["mob_hp"][0])))


# ---- R6 CP>=100 自动 S技（普通行动，不是抢S） ----------------------
c = make_battle([62112])
c.state["cp"] = {0: 200}
orig_choose = B._auto_choose_action
B._auto_choose_action = lambda conn, order: ("scraft", 1322162)
try:
    assert B.on_action_request(c, [2])
finally:
    B._auto_choose_action = orig_choose
assert has_cmd(c, B.C2_SBREAK), c.pushes
assert has_cmd(c, B.C2_ATTACK), c.pushes
assert B._cp_get(c, 0) < 200, B._cp_get(c, 0)
print("R6 OK：CP200 自动 S技 → 210 SBreak + 203 攻击（CP %s）"
      % B._cp_get(c, 0))


# ---- R7 半自动（AiMode=1）不吃全自动选招规则 ----------------------
c = make_battle([62112])
c.state["cp"] = {0: 200}
assert B.on_action_request(c, [1])
assert not has_cmd(c, B.C2_SBREAK), c.pushes
assert not has_cmd(c, B.C2_SPELL), c.pushes
assert has_cmd(c, B.C2_ATTACK), c.pushes
print("R7 OK：AiMode=1 半自动只普攻（不出 S技/魔法）")


# ---- R8 魔法吟唱中切半自动：只结算待发动アーツ，不再起新魔法 ------
c = make_battle([4808])
c.state["cp"] = {0: 20}
orig_choose = B._auto_choose_action
B._auto_choose_action = lambda conn, order: ("art", 140)
try:
    assert B.on_action_request(c, [2])
finally:
    B._auto_choose_action = orig_choose
assert has_cmd(c, B.C2_SPELL) and not has_cmd(c, B.C2_ATTACK)
assert B._spelling_get(c, 0)
efo = B.enemy_first_order(c)
c.state["atb"] = [[0, 0, 0, 0], [efo, 10, 100, 1]]
c.pushes.clear()
assert B.on_action_request(c, [1])       # 切半自动
assert has_cmd(c, B.C2_ATTACK), c.pushes
assert not has_cmd(c, B.C2_SPELL), c.pushes
assert not B._spelling_get(c, 0)
print("R8 OK：吟唱中切半自动 → 只结算原アーツ，不再起新魔法")

print("\nALL OK")
