# -*- coding: utf-8 -*-
"""wa179b：战斗实机问题回归（敌方属性/炎伤/走位/击退）。"""
import json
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


def battle_with_enemy_roles():
    c = C()
    B.run_auto_battle(c, {
        "roles": [800672], "uids": ["e0"], "group": 1, "lv": 1,
        "spds": [20.0], "hps": [1.0], "atk": 8012,
        "atk_list": [8012], "hp_override": True,
        "enemy_roles": [{"attribute": {
            "1": 100000, "2": 100000, "3": 100, "4": 100, "5": 60,
            "6": 500, "7": 300, "8": 400, "9": 350, "10": 20,
            "11": 4, "12": 90, "13": 80, "14": 2}}],
    })
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [100000.0]
    c.state["enemy_pos"] = {"1": (5, 0)}
    c.state["player_pos_by_order"] = {"0": (0, 0)}
    c.state["player_pos"] = (0, 0)
    return c, B.enemy_first_order(c)


# T1：enemy_roles 的 attribute 是最终属性来源（不再只查 _mob_attrs）
c, efo = battle_with_enemy_roles()
assert B._enemy_base_attrs(c, efo).get(7) == 300, B._enemy_base_attrs(c, efo)
assert B._enemy_combat_attr(c, efo, 7) == 300, B._enemy_combat_attr(c, efo, 7)
print("T1 OK：enemy_roles DEF=300（_enemy_base_attrs/combat）")

# T2：DEF DOWN（119 / case519 -20%）进入敌方伤害公式与实时属性
B.gm_apply_status(c, 119, 3, extra=[2, 20], orders=[efo])
assert int(B._enemy_combat_attr(c, efo, 7)) == 240, \
    B._enemy_combat_attr(c, efo, 7)
_t = [x for x in B.gm_battle_targets(c)["targets"]
      if int(x["order"]) == efo][0]
assert int(_t["attrs"]["7"]) == 240, _t
assert int(_t["max_hp"]) == 100000, _t
print("T2 OK：DEF DOWN -20%% → 300→240（伤害公式+实时属性）；MaxHp=100000")

# T3：炎伤按 MaxHp 的 STATUS_DOT_PCT 扣血（enemy_roles 的 attribute["2"]）
c, efo = battle_with_enemy_roles()
c.state["pstatus"] = {str(efo): [
    {"id": 102, "case": 1047, "left": 3, "params": [3, 0, 0, 0, 0, 0],
     "fresh": False}]}
c.state["at_bonus_turn_seq"] = 1
B._status_tick(c, efo)
_pct = int(B.STATUS_DOT_PCT[1047])
_dmg = max(1, int(round(100000 * _pct / 100.0)))
assert int(c.state["mob_hp"][0]) == 100000 - _dmg, c.state["mob_hp"]
_fl = c.state.get("_dot_float_infos") or []
assert _fl, c.state
_ai = _fl[0]["attackees_info"][str(efo)]
assert _ai["diff_hp"] == -_dmg and _ai["is_hit"] is True, _ai
print("T3 OK：炎伤 %s%% → 100000→%d + 跳字 -%d（随本次 225 追加）"
      % (_pct, 100000 - _dmg, _dmg))

# T4：走位——近战技先走到目标相邻格；自身圆心技原地
c, efo = battle_with_enemy_roles()
pos = B._skill_move_to(c, 0, [efo], 121051, {})
assert pos == (4, 0), pos
pos2 = B._skill_move_to(c, 0, [efo], 121251, {})
assert pos2 == (0, 0), pos2
# 客户端点选点显示目标已经在面前（相邻）→ 不再移动（即使账本旧）
pos3 = B._skill_move_to(c, 0, [efo], 121051, {"x": 1, "y": 0})
assert pos3 == (0, 0), pos3
print("T4 OK：百烈撃 rng0 → 走到 (4,0)；雷光撃 self_only → 原地；"
      "目标在面前（点选点 (1,0)）→ 不移动")

# T5：击退——direction 4 且距离 5 → 沿连线到地图边缘
c, efo = battle_with_enemy_roles()
nxt = B._kb_destination(c, 0, efo, 5, 4)
assert nxt == (16, 0), nxt
nxt1 = B._kb_destination(c, 0, efo, 1, 4)
assert nxt1 == (6, 0), nxt1
print("T5 OK：百烈撃 5格 → 地图边缘 (16,0)；1格 → (6,0)")

# T6：Guard 回合敌方抢S → 我方全员 guard（S技伤害 0）
c, efo = battle_with_enemy_roles()
c.state["at_guard"] = {0: True}
_info = B._interrupt_info(c, efo, 1322162)
for _o, _ai in _info["attackees_info"].items():
    assert int(_ai.get("diff_hp") or 0) == 0, _ai
    assert _ai.get("is_guard") is True, _ai
print("T6 OK：Guard 回合敌方抢S → 我方全员 is_guard/diff_hp=0")

# T7：抢S把出手者打死 → 本手取消，不再对敌人造成伤害
c = C()
B.run_auto_battle(c, {
    "roles": [800672], "uids": ["e0"], "group": 1, "lv": 1,
    "spds": [20.0], "hps": [100000.0], "atk": 8012,
    "atk_list": [8012], "hp_override": True,
    "scrafts": [1322162], "enemy_cp": 200,
    "enemy_roles": [{"attribute": {
        "1": 100000, "2": 100000, "5": 200, "6": 500, "7": 300,
        "8": 400, "9": 350, "10": 20, "11": 4, "12": 90,
        "13": 80, "14": 2}}],
})
efo = B.enemy_first_order(c)
c.state["role_hp"] = [1]
c.state["role_hp_max"] = [5000]
c.state["mob_hp"] = [100000.0]
c.state["cp"] = {efo: 200}
# 关掉 62112 的不死蝶系被动，确保这一发真的致死
c.state["passive_fx"] = {"roles": {}, "auras": []}
c.state["pstatus"] = {}
_estr = [json.dumps([1]), json.dumps([efo + 1]),
         json.dumps(121051), json.dumps({"x": 5, "y": 0})]
_before = int(c.state["mob_hp"][0])
assert B.on_player_attack(c, _estr)
assert int(c.state["role_hp"][0]) <= 0, c.state["role_hp"]
assert int(c.state["mob_hp"][0]) == _before, c.state["mob_hp"]
print("T7 OK：抢S打死出手者 → 本手取消（敌人 HP 不变）")

print("ALL OK（wa179b）")
