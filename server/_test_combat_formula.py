# -*- coding: utf-8 -*-
"""③⁸⁸ 战斗公式批次（2026-10-21 用户第 1/3/4/5 条）。

覆盖：
  C1 元素克制表：100286 effect 141（地弱点 170 / 水耐性 70）；
  C2 玩家攻击元素标记 is_overcoming / is_resistant；
  C3 敌方 SPD 覆盖：GM spec spd=100 必须进 ATB（旧实现被 mob_spd 覆盖）；
  C4 敌方伤害公式：敌 STR 10000 vs 我 DEF → 伤害 = 10000×100%−DEF；
  C5 月光蝶 709(case1080) → 观察面板会心伤害 50+600，暴击实际 ×7.5；
  C6 戦闘不能回避：致死 HP→1，普攻再獲得 / アーツ递减；
  C7 元素承伤状态 712 / 属性 debuff 519 生效。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import role_attrs as RA

ROSTER = [2505, 302, 62112, 62006]


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(role=100286, hp=1000000.0, spd=None, str_=None, ats=None):
    c = FakeConn({"deploy": list(ROSTER)})
    spec = {"roles": [role], "uids": ["t-%s" % role], "group": 1,
            "lv": 1, "spds": [spd if spd is not None else 20.0],
            "hps": [hp], "atk": 8038, "atk_list": [8038],
            "spd_override": True}
    if str_ is not None:
        spec["strs"] = [str_]
    if ats is not None:
        spec["atss"] = [ats]
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [100000] * 4
    c.state["role_hp_max"] = [100000] * 4
    c.state["passive_fx"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = []
    for k in ("at_crit_actor", "at_guard", "at_death_actor"):
        c.state[k] = {}
    c.pushes.clear()
    return c


print("================ ③⁸⁸ combat ================")

# C1 元素表
d = B._element_data()
assert d["roles"]["100286"] == {"element": 2, "effect": 141}
assert d["effects"]["141"] == [170, 70, 70, 120, 145, 145, 145]
m, weak, resist = B._element_multiplier(100286, 1)
assert (round(m, 2), weak, resist) == (1.7, True, False)
m, weak, resist = B._element_multiplier(100286, 2)
assert (round(m, 2), weak, resist) == (0.7, False, True)
print("C1 OK：100286 地弱点×1.7 / 水耐性×0.7（design_2 element_effect 141）")

# C2 玩家元素标记（100286 对地 100 魔法弱点）
c = make_conn(role=100286, spd=20.0)
efo = B.enemy_first_order(c)
dmg_w, crit_w, el_w = B.player_damage(c, 2, 100, efo)   # 100 = arts_ea? earth
dmg_n, crit_n, el_n = B.player_damage(c, 2, 1100, efo)  # 1100 also earth
assert el_w == 1 and el_n == 1, (el_w, el_n)
assert dmg_w > 0 and dmg_n > 0
print("C2 OK：地属性技能对 100286 标记弱点（damage %s/%s）" % (dmg_w, dmg_n))

# C3 SPD 覆盖
c = make_conn(role=15103, spd=100.0)
efo = B.enemy_first_order(c)
spd = B._client_base_spd(c, efo)
assert spd == 100, ("GM spec SPD=100 必须进 ATB", spd)
assert B._atb_spd(c, efo) == 100
print("C3 OK：测试战斗 SPD=100 → _client_base_spd=%s" % spd)

# C4 敌方伤害公式（STR 10000 vs 莉夏 final DEF）
c = make_conn(role=15103, spd=20.0, str_=10000.0)
efo = B.enemy_first_order(c)
dfn = B._player_combat_attr(c, 2, 7)
d, magic, weak, resist, crit = B._enemy_attack_damage(c, efo, 8038, 2)
lo = int(10000 * 1.0 * 0.95 - dfn) - 2
hi = int(10000 * 1.0 * 1.05 - dfn) + 2
assert magic is False
assert lo <= d <= hi, ("敌 STR 10000 伤害应在公式区间", d, (lo, hi), dfn)
print("C4 OK：敌 STR10000 vs 我 DEF %.0f → %d（区间 %s）"
      % (dfn, d, (lo, hi)))

# C5 月光蝶 709：观察会心伤害 +600，暴击伤害 ×7.5
c = make_conn(role=15103, spd=20.0)
c.state["passive_fx"] = {"roles": {"2": {"crit": 100.0}}, "auras": []}
c.state["pstatus"]["2"] = [{"id": 709, "case": 1080, "left": 6,
                            "params": [6, 600, 0, 0, 0, 0], "fresh": True}]
obs = B._observe_values(c, 2)
assert obs["crit_extra"] == 650, obs
efo = B.enemy_first_order(c)
d_crit, crit, _ = B.player_damage(c, 2, 8012, efo)
assert crit is True
# 清掉 709，同一属性下非暴伤对照
c.state["pstatus"]["2"] = []
d_base, crit2, _ = B.player_damage(c, 2, 8012, efo)
assert crit2 is True
ratio = d_crit / float(max(1, d_base))
# 两发都暴击：基准 1.5×，月光蝶后 1.5+6.0=7.5× → 比值 5.0
assert 4.5 < ratio < 5.5, ("月光蝶 +600% 必须进伤害公式", d_crit, d_base, ratio)
print("C5 OK：观察会心伤害 %s / 暴击倍率 %.2f×（相对无月光蝶暴击）"
      % (obs["crit_extra"], ratio))

# C6 戦闘不能回避：普攻再獲得 / アーツ递减
c = make_conn(role=15103, spd=20.0)
c.state["passive_fx"] = {"roles": {"2": {
    "survive_cap": 4, "survive_left": 4, "survive_reacquire": True,
    "survive_add": 12309, "survive_params": [0] * 6,
    "magic_null_cap": 5, "magic_null_left": 5, "magic_null_turns": 7,
}}, "auras": []}
d1, p1 = B._apply_player_damage(c, 2, 200000, magic=False, reacquire=True)
assert p1 and c.state["role_hp"][2] == 1
assert c.state["passive_fx"]["roles"]["2"]["survive_left"] == 4
# 魔攻无效盾会先把アーツ变成 0；这里只验回避层数递减
c.state["passive_fx"]["roles"]["2"]["magic_null_left"] = 0
d2, p2 = B._apply_player_damage(c, 2, 200000, magic=True, reacquire=False)
assert p2 and c.state["passive_fx"]["roles"]["2"]["survive_left"] == 3
print("C6 OK：戦闘不能回避 普攻再獲得4 / アーツ递减4→3")

# C7 元素承伤状态 712 + 属性 debuff 519
c = make_conn(role=15103, spd=20.0, str_=10000.0)
efo = B.enemy_first_order(c)
base = B._player_combat_attr(c, 2, 7)
c.state["pstatus"]["2"] = [
    {"id": 9019, "case": 712, "left": 2, "params": [2, 5, 20, 0, 0, 0]},
    {"id": 120, "case": 519, "left": 3, "params": [0, 2, 30, 0, 0, 0]},
]
now = B._player_combat_attr(c, 2, 7)
assert now < base, ("519 DEF-30% 应降低防御", base, now)
# 712 时间元素承伤 +20%：敌 skill 8038 元素 0，不触发；直接查 mods
mods = B._combat_status_mods(c, 2)
assert mods["elem_taken"].get(5) == 20 and mods["elem_taken"].get(0) is None
print("C7 OK：519 DEF %.0f→%.0f / 712 时间承伤 +20%%" % (base, now))

# C8 全链路：敌普攻触发戦闘不能回避 → HP 停在 1、**不进死亡**
# （③⁹²：旧实现写 HP=0+538 会让客户端先播死亡动作再爬起来，已废弃）
c = make_conn(role=15103, spd=100.0, str_=200000.0)
efo = B.enemy_first_order(c)
c.state["passive_fx"] = {"roles": {"2": {
    "survive_cap": 4, "survive_left": 4, "survive_reacquire": True,
    "survive_add": 12309, "survive_params": [0] * 6,
    "magic_null_cap": 0, "magic_null_left": 0, "magic_null_turns": 0,
}}, "auras": []}
c.state["atb"] = [[efo, 100, 0, 0], [0, 95, 5, 1], [1, 95, 5, 2],
                  [2, 95, 5, 3], [3, 95, 5, 4]]
_pick0 = B._pick_player_target
_a0, _c0 = B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE
B._pick_player_target = lambda conn: 2
B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = 0.0, 0.0
try:
    assert B.on_action_request(c)
finally:
    B._pick_player_target = _pick0
    B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = _a0, _c0
assert c.state["role_hp"][2] == 1, c.state["role_hp"]
raw = "\n".join(s for _, _, _, strs in c.pushes if strs
                for row in strs for s in row)
assert ('"id":538' not in raw and '"id": 538' not in raw), \
    "戦闘不能回避不应挂 Resurrect 538（那是真正的复活药）"
assert ('"hp":0' not in raw and '"hp": 0' not in raw), \
    "role_update 不能再写 HP=0（会把单位加进客户端 Deaths 播死亡动作）"
assert ('"hp":1' in raw or '"hp": 1' in raw), \
    "role_update 应直接写 HP=1（回避，不进战斗不能）"
# 不再有延迟 224：动作包本身就是最终血量
import time as _time
_time.sleep(1.0)
assert not any(u32 and u32[0] and u32[0][0] == 224
               and s32 and s32[0] and s32[0][:2] == [2, 1]
               for _, u32, s32, _ in c.pushes), "不应再推延迟 224"
print("C8 OK：戦闘不能回避全链路（HP=1、无 538、无延迟 224、不进死亡）")

print("\nALL OK")
