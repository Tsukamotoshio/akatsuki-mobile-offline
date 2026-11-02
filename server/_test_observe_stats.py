# -*- coding: utf-8 -*-
"""观察面板三属性（2026-10-21，用户第 5 条）。

O1 _observe_values：被动 + Aura + buff（702/678/676）合计；
O2 会心基础伤害以 +50 起算；
O3 _sync_observe_stats 推 3 个 224（attr 24/19/21）并记 observe_stats。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402


class FakeConn:
    def __init__(self):
        self.state = {
            "passive_fx": {
                "roles": {"0": {"dmg_pct": 50.0, "crit": 8.0,
                                "crit_extra": 25.0}},
                "auras": [{"order": 0, "dmg_pct": 10.0, "crit": 2.0,
                           "crit_extra": 5.0}],
            },
            "role_hp": [100],
            "pstatus": {"0": [
                {"id": 1, "case": 702, "params": [3, 2, 5, 0, 0, 0]},
                {"id": 2, "case": 678, "params": [3, 2, 3, 0, 0, 0]},
                {"id": 3, "case": 676, "params": [3, 2, 7, 0, 0, 0]},
            ]},
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


B.player_starter_roles = lambda conn=None: [62112]
B.bench_roles = lambda conn=None: []

c = FakeConn()
v = B._observe_values(c, 0)
assert v["dmg"] == 65, v          # 50+10 被动/光环 + 5 buff
assert v["crit"] == 13, v         # 8+2+3
assert v["crit_extra"] == 87, v   # 50 基础 + 25 + 5 + 7
print("O1 OK：被动+Aura+buff -> 伤害+65% / 会心13% / 会心伤害+87%")

# 会心基础 50（无任何加成）
c2 = FakeConn()
c2.state["passive_fx"] = {}
c2.state["pstatus"] = {}
v2 = B._observe_values(c2, 0)
assert v2["crit_extra"] == 50 and v2["dmg"] == 0 and v2["crit"] == 0, v2
print("O2 OK：无加成时 会心伤害基数 = +50%")

n = B._sync_observe_stats(c)
assert n and "0" in n, n
attrs = [(p[3][0][1], p[3][0][2]) for p in c.pushes
         if p[0] == B.R.C_BATTLE and p[1] and p[1][0][0] == 224]
got = {a: val for a, val in attrs}
assert got.get(24) == 65 and got.get(19) == 13 and got.get(21) == 87, got
assert c.state["observe_stats"]["0"] == v, c.state["observe_stats"]
print("O3 OK：_sync_observe_stats 推 224 attr24=65 / attr19=13 / attr21=87")
print("ALL OK")
