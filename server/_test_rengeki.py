# -*- coding: utf-8 -*-
"""護るべき絆 連撃 自测（wa150）。

R1 敌方戦闘不能回避解析：role 201 的 craftGroup 201 有 case1058 被动
R2 連撃：6 Hit × STR×5，无视减伤，CP-10/Hit
R3 目标 HP 不足以承受全部 6 Hit 时提前停止
R4 800672（黎恩）没有戦闘不能回避 → cap=0（連撃条件不会触发）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B  # noqa: E402


class C:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []
        self.addr = "test"

    def push(self, *a, **k):
        self.pushes.append((a, k))


def conn_for(role, hp=100000.0):
    c = C({"deploy": [62112], "team_sub": [],
           "battle_mobs": {"roles": [role], "group": 1, "lv": 1,
                           "uids": ["e1"]},
           "role_hp": [1000, hp], "role_hp_max": [1000, hp],
           "mob_hp": [hp], "cp": {0: 100, 1: 100},
           "passive_fx": {"roles": {"0": {
               "rengeki": True, "rengeki_chance": 100,
               "rengeki_hits": 6, "rengeki_mult": 5, "rengeki_cp": 10,
               "rengeki_src": 1322193}}, "auras": []}})
    return c


# R1 敌方 survive 解析
c = conn_for(201)
st = B._enemy_survive_state(c, B.enemy_first_order(c))
assert st["cap"] > 0, st
print("R1 OK：敌方戦闘不能回避 cap=%s（status %s）"
      % (st["cap"], st.get("add")))

# R2 6 Hit × STR×5
c = conn_for(800672)
B._player_combat_attr = lambda conn, order, attr: 1000
hps = [100000.0]
hp_after, diffs, upd = {}, {}, {}
total = B._apply_rengeki(c, 0, 1, hps, hp_after, diffs, upd)
assert total == 30000, total
assert hps == [70000.0], hps
assert c.state["cp"][1] == 40, c.state["cp"]
assert diffs[1] == -30000 and upd[1]["hp"] == 70000
print("R2 OK：連撃 6 Hit × STR×5 = %d（CP 100→40）" % total)

# R3 目标只剩 2 Hit 的血 → 提前停止
c = conn_for(800672, hp=8000.0)
c.state["mob_hp"] = [8000.0]
hps = [8000.0]
hp_after, diffs, upd = {}, {}, {}
total = B._apply_rengeki(c, 0, 1, hps, hp_after, diffs, upd)
assert total == 8000, total
assert hps == [0.0], hps
assert c.state["cp"][1] == 80, c.state["cp"]   # 2 Hit
print("R3 OK：目标血不足 → 提前停止（2 Hit，HP 0，CP 100→80）")

# R4 黎恩 800672 没有 survive
c = conn_for(800672)
st = B._enemy_survive_state(c, B.enemy_first_order(c))
assert st["cap"] == 0, st
print("R4 OK：800672（黎恩）cap=0 → 連撃条件不会触发")
print("ALL OK（R1-R4）")
