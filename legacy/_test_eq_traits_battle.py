# -*- coding: utf-8 -*-
"""改造特殊词条在真实战斗公式里的接线：会心傷害 / 必殺の目。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import player_data as PD

ROSTER = [2505, 302, 62112, 62006]
FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


def make_conn():
    c = C({"deploy": list(ROSTER)})
    spec = {"roles": [15103], "uids": ["t-15103"], "group": 1, "lv": 1,
            "spds": [20.0], "hps": [1000000.0], "atk": 8038,
            "atk_list": [8038], "spd_override": True}
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [100000] * 4
    c.state["role_hp_max"] = [100000] * 4
    c.state["pstatus"] = {}
    c.state["passive_fx"] = {"roles": {"2": {"crit": 100.0}}, "auras": []}
    c.state["at_bonus_queue"] = []
    for k in ("at_crit_actor", "at_guard", "at_death_actor"):
        c.state[k] = {}
    c.pushes.clear()
    return c


def set_traits(c, traits):
    c.state["equip_items"] = {"role-local-62112": {
        "1": {"iid": 410000, "attr": {"eq_traits": traits}}}}
    c.state.pop("eq_trait_cache", None)


# 基线：强制暴击、无改造词条
c = make_conn()
set_traits(c, {})
efo = B.enemy_first_order(c)
base, crit, _ = B.player_damage(c, 2, 8012, efo)
chk(crit, "B1 基线强制暴击")

# 会心強化：暴击伤害 +20（1.5→1.7 倍）
set_traits(c, {"1": "crit_boost"})
boost, crit2, _ = B.player_damage(c, 2, 8012, efo)
chk(crit2, "B2 会心強化仍然暴击")
ratio = boost / float(max(1, base))
# 战斗伤害有 ±5% 浮动：1.7/1.5=1.133，两次随机后理论区间约 1.025–1.253。
chk(1.02 < ratio < 1.26,
    "B2 会心強化伤害提升（base %s → %s，x%.3f）" % (base, boost, ratio))

# 必殺の目：目标 HP 1000/1,000,000 <12%，暴击率 100% → 斩杀
c.state["mob_hp"] = [1000]
B._enemy_base_attrs = lambda conn, order: {2: 1000000}
set_traits(c, {"1": "crit_exec"})
c.state["pstatus"]["2"] = [{"id": 999, "case": 538, "left": 3,
                            "params": [3, 0, 50, 0, 0, 0],
                            "fresh": True}]
c.state["eq_exec_used"] = False
exec_dmg, crit3, _ = B.player_damage(c, 2, 8012, efo)
chk(crit3 and exec_dmg >= 1000,
    "B3 必殺の目斩杀低血目标（damage %s）" % exec_dmg)
chk(bool(c.state.get("eq_exec_used")), "B3 斩杀每场只标记一次")

print("ALL OK — 改造词条战斗接线" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
