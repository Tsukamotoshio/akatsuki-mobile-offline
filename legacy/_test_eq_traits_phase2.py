# -*- coding: utf-8 -*-
"""第二阶段改造词条：守護/疾風/錬気 的数值与接线。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import equip_affix as EA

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
    c.state["passive_fx"] = {}
    c.state["at_bonus_queue"] = []
    for k in ("at_crit_actor", "at_guard", "at_death_actor"):
        c.state[k] = {}
    c.pushes.clear()
    return c


def gear(c, traits, rid=62112):
    c.state["equip_items"] = {"role-local-%d" % int(rid): {
        "1": {"iid": 410000, "attr": {"eq_traits": traits}}}}
    c.state.pop("eq_trait_cache", None)


# T1 trait_bonus / 共鸣
b = EA.trait_bonus(["guard_wall", "guard_counter", "wind_spd", "wind_first",
                    "cp_gain", "cp_save"])
chk(b["guard_wall"] == 10 and b["guard_counter"] == 35,
    "T1 守護2条 共鸣I：反击+15")
chk(b["wind_spd"] == 6 and b["wind_start_at"] == 30,
    "T1 疾風2条 共鸣I：开场AT+10")
chk(b["cp_gain"] == 20 and b["cp_save"] == 10 and b["cp_start"] == 30,
    "T1 錬気2条 共鸣I：开场CP+30")
b3 = EA.trait_bonus(["guard_wall", "guard_counter", "guard_retaliate",
                     "wind_spd", "wind_first", "wind_chase",
                     "cp_gain", "cp_save", "cp_surge"])
chk(b3["guard_wall"] == 15 and b3["wind_kill_at"] == 15
    and b3["cp_s_after_at"] == 10, "T1 共鸣II")

# T2 疾風 SPD：ATB +6
c = make_conn()
base = B._atb_spd(c, 2)
gear(c, {"0": "wind_spd"})
_now = B._atb_spd(c, 2)
chk(base + 6 <= _now <= base + 7,
    "T2 疾風 ATB SPD +6（%s → %s）" % (base, _now))

# T3 錬気：CP 获得 +20%
c = make_conn()
gear(c, {})
c.state["cp"] = {"2": 25}
v0 = B._cp_add(c, 2, 10)
gear(c, {"0": "cp_gain"})
c.state["cp"] = {"2": 25}
v1 = B._cp_add(c, 2, 10)
chk(v0 == 35 and v1 == 37, "T3 錬気 CP+20%（35 → 37）")

# T4 節約：CP 消耗 -10%
c = make_conn()
gear(c, {})
cost0 = B._cp_skill_charge(c, 2, 1322144)
gear(c, {"0": "cp_save"})
cost1 = B._cp_skill_charge(c, 2, 1322144)
chk(cost0 == 20 and cost1 == 18, "T4 節約 CP消耗 -10%（20 → 18）")

# T5 鉄壁：受到伤害 -10%
c = make_conn()
gear(c, {})
B._apply_player_damage(c, 2, 1000)
hp0 = c.state["role_hp"][2]
c = make_conn()
gear(c, {"0": "guard_wall"})
B._apply_player_damage(c, 2, 1000)
hp1 = c.state["role_hp"][2]
chk(hp0 == 99000 and hp1 == 99100, "T5 鉄壁 1000→900 伤害")

# T6 不屈：致命伤留 1 HP，每场一次
c = make_conn()
gear(c, {"0": "guard_indomitable"})
c.state["role_hp"][2] = 50
B._apply_player_damage(c, 2, 9999)
chk(c.state["role_hp"][2] == 1, "T6 不屈 致命伤 → 1 HP")
B._apply_player_damage(c, 2, 9999)
chk(c.state["role_hp"][2] == 0, "T6 不屈 第二次不再发动")

# T7 先手：timeline AT +20（选一个不是队首的角色，避免 0 延迟 clamp）
c = make_conn()
gear(c, {}, rid=2505)
B.timeline_payload(c)
u0 = next(u for u in c.state["atb"] if int(u[0]) == 0)
d0 = int(u0[2])
c = make_conn()
gear(c, {"0": "wind_first"}, rid=2505)
B.timeline_payload(c)
u1 = next(u for u in c.state["atb"] if int(u[0]) == 0)
print("T7 delays order0", d0, int(u1[2]),
      "traits", B._eq_trait_keys(c, 0))
chk(d0 - int(u1[2]) == 20, "T7 先手 开场 AT -20")

# T8 錬気共鸣 I：开场 CP +30（不叠加錬気的 +20%）
c = make_conn()
gear(c, {"0": "cp_gain", "1": "cp_save"})
c.state["cp"] = {"2": 25}
B.apply_guild_battle_bonus(c)
chk(int(c.state["cp"].get(2)) == 55,
    "T8 錬気共鸣 开场 CP 25→55（实际 %s）" % c.state["cp"].get(2))

# T9 奔流：S技伤害 +25%
c = make_conn()
gear(c, {})
efo = B.enemy_first_order(c)
base_s, _, _ = B.player_damage(c, 2, 1322162, efo)
c = make_conn()
gear(c, {"0": "cp_flow"})
d_flow, _, _ = B.player_damage(c, 2, 1322162, efo)
chk(d_flow > base_s * 1.15,
    "T9 奔流 S技伤害 +25%%（%s → %s）" % (base_s, d_flow))

print("ALL OK — 第二阶段词条" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
