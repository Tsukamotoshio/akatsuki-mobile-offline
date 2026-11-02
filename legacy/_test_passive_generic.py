# -*- coding: utf-8 -*-
"""wa173 被动/指挥技通用数值接入回归。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {
            "deploy": [62112], "team_sub": []}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def battle(n=1):
    c = C()
    B.run_auto_battle(c, {"roles": [100128] * n,
                          "uids": ["e%d" % i for i in range(n)],
                          "group": 1, "lv": 1,
                          "spds": [16.0] * n, "hps": [1000.0] * n,
                          "atk": 9301, "atk_list": [9301] * n,
                          "hp_override": True})
    c.state["role_hp"] = [5000] * (n + 1)
    c.state["role_hp_max"] = [5000] * (n + 1)
    c.state["mob_hp"] = [1000.0] * n
    c.state["passive_status_params"] = {}
    c.state["passive_fx"] = {}
    c.state["pstatus"] = {}
    return c, B.enemy_first_order(c)


# P1：属性 case 518（DEF+10%）进 _attr_mods / 实际 DEF
c, efo = battle()
base_def = B._player_combat_attr(c, 0, 7)
# 86 不是 518；直接写 pstatus 更可控
c.state["pstatus"]["0"] = [{"id": 8002, "case": 518,
                            "params": [3, 2, 10, 0, 0, 0], "left": 3}]
flat, pct = B._attr_mods(c, 0)
assert pct.get(7) == 10, (flat, pct)
assert B._player_combat_attr(c, 0, 7) > base_def
print("P1 OK：518 DEF+10% → _attr_mods pct[7]=10")

# P2：695 CP 消耗率 -6%（50 → 47）
c, efo = battle()
# 2026-10-27 wa305：原版开局 CP=25，肯定不够 50 消耗；测试折扣本身，
# 先给足 100（不改生产逻辑）。
c.state.setdefault("cp", {})[0] = 100
c.state["pstatus"]["0"] = [{"id": 221, "case": 695,
                            "params": [0, 2, 6, 0, 0, 0], "left": 99}]
assert B._cp_skill_charge(c, 0, 2004) == 47, B._cp_skill_charge(c, 0, 2004)
print("P2 OK：695 CP 消耗率 -6%（50→47）")

# P3：683 水 EP 消耗 -15%（10 → 8）
c, efo = battle()
c.state["pstatus"]["0"] = [{"id": 8017, "case": 683,
                            "params": [0, 2, 15, 0, 0, 0], "left": 99}]
c.state["role_ep"] = {0: 100}
upd = {}
B._ep_pay(c, 0, 38, upd)
assert c.state["role_ep"][0] == 92, c.state["role_ep"]
print("P3 OK：683 水 EP 消耗 -15%（10→8，EP100→92）")

# P4：1065 全元素战技延迟 -10%
c, efo = battle()
c.state["pstatus"]["0"] = [{"id": 223, "case": 1065,
                            "params": [0, 2, 10, 0, 0, 0], "left": 99}]
assert B._tarry_rate(c, 0, 2004) == 90.0, B._tarry_rate(c, 0, 2004)
print("P4 OK：1065 战技延迟 -10% → 90")

# P5：1075 全元素咏唱延迟 -10%
c, efo = battle()
c.state["pstatus"]["0"] = [{"id": 196, "case": 1075,
                            "params": [0, 10, 0, 0, 0, 0], "left": 99}]
assert B._tarry_rate(c, 0, 38, spell=True) == 90.0
print("P5 OK：1075 咏唱延迟 -10% → 90")

# P6：706 受击减伤 +20
c, efo = battle()
c.state["pstatus"]["0"] = [{"id": 9002, "case": 706,
                            "params": [0, 2, 20, 0, 0, 0], "left": 99}]
mods = B._combat_status_mods(c, 0)
# 706-709 现在只走 _attr_mods 的 RoleAttribute 26/27（伤害路径同时读
# _combat_status_mods 和 _attr_mods，两处都算会双重计数）。
_flat, _pct = B._attr_mods(c, 0)
assert _pct.get(26) == 20 and mods["dmg_rate"] == 0, (_pct, mods)
print("P6 OK：706 受击减伤 +20%（不再误算成输出/不双重计数）")

# P7：542 地元素追加 +3（flat[51]）
c, efo = battle()
c.state["pstatus"]["0"] = [{"id": 8601, "case": 542,
                            "params": [0, 1, 3, 0, 0, 0], "left": 99}]
flat, pct = B._attr_mods(c, 0)
assert flat.get(51) == 3, (flat, pct)
print("P7 OK：542 地元素追加 +3（flat[51]=3）")

# P8：1091 追加暴击 30%
c, efo = battle()
c.state["pstatus"]["0"] = [{"id": 11823, "case": 1091,
                            "params": [0, 1, 2, 30, 0, 0], "left": 99}]
assert B._combat_status_mods(c, 0)["extra_crit"] == 30
print("P8 OK：1091 追加暴击 +30")

# P9：260 回合 CP 回复（被动账本）
c, efo = battle()
c.state["atb"] = [[0, 0, 0, 0], [efo, 100, 0, 1]]
c.state["at_bonus_turn_seq"] = 3
c.state["passive_fx"] = {"roles": {"0": {"cp_per_turn": 10.0}},
                         "auras": []}
c.state["cp"] = {0: 100}
B._cp_turn_gain(c)
assert c.state["cp"][0] == 110, c.state["cp"]
print("P9 OK：260 回合 CP +10（100→110）")

# P10：714 回复量 +50%
c, efo = battle()
c.state["passive_fx"] = {"roles": {"0": {"gain_hp": 50.0}}, "auras": []}
assert abs(B._heal_gain(c, 0) - 1.5) < 1e-6, B._heal_gain(c, 0)
print("P10 OK：714 回复量 +50% → ×1.5")

# P11：Aura 属性给队友，持有者不双算
c = C({"deploy": [62112, 2505], "team_sub": []})
B.run_auto_battle(c, {"roles": [100128], "uids": ["e"], "group": 1, "lv": 1,
                      "spds": [16.0], "hps": [1000.0], "atk": 9301,
                      "atk_list": [9301], "hp_override": True})
c.state["role_hp"] = [5000, 5000]
c.state["role_hp_max"] = [5000, 5000]
c.state["pstatus"] = {}
c.state["passive_status_params"] = {}
c.state["passive_fx"] = {}
base0 = B._player_combat_attr(c, 0, 7)
base1 = B._player_combat_attr(c, 1, 7)
c.state["passive_fx"] = {
    "roles": {}, "auras": [{
        "order": 0, "str_pct": 0.0, "crit": 0.0, "dmg_pct": 0.0,
        "crit_extra": 0.0, "dmg_point": 0.0, "elem_dmg": {},
        "elem_taken": {}, "tarry": {}, "spell_tarry": {}, "gain_hp": 0.0,
        "lifesteal": 0.0, "hp_convert": 0.0, "ep_convert": 0.0,
        "cp_convert": 0.0, "cp_per_turn": 0.0, "extra_crit": 0.0,
        "ignore_shield": 0.0, "dmg_by_lost_hp": 0.0,
        "dmg_by_skill_type": [], "attr_flat": {}, "attr_pct": {7: 10.0}}]}
# 把 aura 的 DEF+10% 同时放进持有者 passive_status_params（模拟真实数据）
c.state["passive_status_params"] = {("role-local-62112", 8002):
                                    [0, 2, 10, 0, 0, 0]}
own = B._player_combat_attr(c, 0, 7)
ally = B._player_combat_attr(c, 1, 7)
# 持有者只应吃到一次 +10%（_attr_mods），队友吃 aura +10%
assert own > base0 and own <= base0 * 1.11, (base0, own)
assert ally > base1 and ally <= base1 * 1.11, (base1, ally)
print("P11 OK：Aura DEF+10% 给队友，持有者不双算")

print("ALL OK（passive generic）")
