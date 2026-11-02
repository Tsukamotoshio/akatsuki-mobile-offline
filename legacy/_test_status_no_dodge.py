# -*- coding: utf-8 -*-
"""无法行动状态（气绝/石化/睡眠/冻结）禁止闪避与反击（2026-11-02 反馈）。

D1 普通目标仍会 MISS
D2 冻结/石化/气绝/睡眠目标被强制命中
D3 被冻结的敌人不能反击
D4 被石化的我方不能反击
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class C:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []
        self.addr = "127.0.0.1"

    def push(self, *a, **k):
        self.pushes.append((a, k))


def block(case, sid=0):
    return {"pstatus": {"0": [{"id": sid or 1000 + case, "case": case,
                               "left": 3, "params": [3, 0, 0, 0, 0, 0]}]}}


_orig_chance = B.hit_chance_percent
_orig_order_role = B.order_role
B.hit_chance_percent = lambda conn, a, d, s=0: 0.0   # 100% MISS
try:
    # D1
    c = C({})
    ok, pct = B.roll_hit(c, 0, 1)
    chk(not ok and pct == 0.0, "D1 普通目标仍会 MISS")

    # D2
    for case, name in ((1048, "冻结"), (1041, "石化"),
                       (1040, "气绝"), (1045, "睡眠")):
        c = C(block(case))
        ok, pct = B.roll_hit(c, 1, 0)
        chk(ok and pct == 100.0, "D2 %s 强制命中" % name)

    # D3
    c = C(block(1048))
    c.state["battle_mobs"] = {"roles": [800001], "hps": [10000]}
    c.state["mob_hp"] = [10000]
    c.state["deploy"] = []
    c.state["roles_owned"] = []
    c.state["team_sub"] = []
    chk(B.enemy_counter_info(c, 0, 1) is None, "D3 冻结敌人不反击")

    # D4
    B.order_role = lambda conn, o: 201
    c = C(block(1041))
    chk(B.player_counter_info(c, 0, 1) is None, "D4 石化我方不反击")
finally:
    B.hit_chance_percent = _orig_chance
    B.order_role = _orig_order_role

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
