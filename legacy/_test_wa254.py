# -*- coding: utf-8 -*-
"""wa254：メルティライズ +30CP / BUFF 魔法不给全队 +5 / 大型敌人免疫位移 /
アイシクルエッジ 打敌人空挥。

2026-10-25 用户四条：
  1. メルティライズ 是每回合 +30CP（旧实现 +10）；
  2. 非攻击魔法不该加 CP——旧实现给 BUFF 魔法的全队目标按「挨打 +5」；
     攻击魔法命中敌人 = 出手者 +10、敌人 +5；
  3. 大体型敌人（3x3，role_sizes=`_size`1）无法被击退/牵引；
  4. アイシクルエッジ 发动时客户端 101 带 attackees=[]，旧实现空挥；
     现在用 103 吟唱时选的目标兜底。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa254"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob=100204, hp=5000):
    c = FakeConn({})
    c.state["deploy"] = [401, 402, 403, 404]
    c.state["team_sub"] = [405, 406]
    c.state["battle_order_roles"] = [401, 402, 403, 404, 405, 406]
    c.state["battle_order_swap"] = {}
    c.state["battle_mobs"] = {
        "roles": [mob], "uids": ["e0"], "group": 1, "lv": 1,
        "spds": [10.0], "hps": [hp], "atk": 9001, "atk_list": [9001],
    }
    c.state["role_hp"] = [1000] * 6
    c.state["role_hp_initial"] = [1000] * 6
    c.state["role_hp_max"] = [1000] * 6
    c.state["mob_hp"] = [hp]
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = []
    c.state["atb"] = [[o, 10.0, (o + 1) * 10, o] for o in range(4)] + \
        [[4, 10.0, 40, 4], [5, 10.0, 50, 5], [6, 10.0, 60, 6]]
    c.state["player_pos_by_order"] = {str(o): (8, 8 + o) for o in range(4)}
    c.state["player_pos"] = (8, 8)
    c.state["role_ep"] = {o: 500 for o in range(6)}
    c.state["cp"] = {}
    c.state["in_battle"] = True
    c.pushes.clear()
    return c


def cast(c, caster, skill_id, targets, point=None, is_spell=True):
    pt = point or {"x": 8, "y": 9}
    if is_spell:
        assert B.on_player_spell(c, [caster + 1, skill_id],
                                 [json.dumps(pt)])
    return B.on_player_attack(
        c, [json.dumps([caster + 1]),
            json.dumps([t + 1 for t in targets]),
            json.dumps(skill_id), json.dumps(pt)])


def last_info(c):
    """最后一条 225 主攻击载荷里的第一条 BattleAttackInfo。"""
    infos = []
    for _m, _u, s32, strs in c.pushes:
        if not (s32 and s32[0] and s32[0][0] == B.POLLING_END):
            continue
        if not strs or len(strs[0]) < 2:
            continue
        try:
            infos = json.loads(strs[0][0]) or []
        except (ValueError, TypeError):
            infos = []
    return infos[0] if infos else {}


# ---- T1 メルティライズ：每回合 CP+30 ----
c = make_conn()
c.state["cp"] = {0: 20}
B._regen_tick(c, 0, {"id": 10301, "case": 1, "params": [5, 0, 0]})
assert B._cp_get(c, 0) == 50, B._cp_get(c, 0)
# 其他 icon 1052 状态仍按 +10（设计无精确数值）
B._regen_tick(c, 0, {"id": 9003, "case": 1, "params": [3, 0, 0]})
assert B._cp_get(c, 0) == 60, B._cp_get(c, 0)
print("T1 OK：メルティライズ +30（20→50），其他 1052 状态 +10（→60）")

# ---- T2 BUFF 魔法（ラ・フォルテ 201）不给全队 +5 ----
c = make_conn()
c.state["cp"] = {o: 50 for o in range(6)}
assert cast(c, 0, 201, [0, 1, 2, 3])
cp_after = [B._cp_get(c, o) for o in range(4)]
assert cp_after == [50, 50, 50, 50], cp_after
print("T2 OK：ラ・フォルテ 全队 CP 不变 %s（旧实现 +5/人）" % cp_after)

# ---- T3 攻击魔法命中敌人：施法者 +10，敌人 +5，队友不变 ----
c = make_conn(mob=100204)
c.state["cp"] = {o: 50 for o in range(6)}
c.state["cp"][B.enemy_first_order(c)] = 0
_orig_dmg = B.player_damage
B.player_damage = lambda *a, **kw: (100, False, 0)
try:
    assert cast(c, 0, 140, [], point={"x": 8, "y": 9})
finally:
    B.player_damage = _orig_dmg
efo = B.enemy_first_order(c)
assert c.state["mob_hp"][0] == 4900, c.state["mob_hp"]
assert B._cp_get(c, 0) == 60, B._cp_get(c, 0)
assert B._cp_get(c, efo) == 5, B._cp_get(c, efo)
assert [B._cp_get(c, o) for o in (1, 2, 3)] == [50, 50, 50]
info = last_info(c)
ai = (info.get("attackees_info") or {}).get(str(efo)) or {}
assert ai.get("diff_hp") == -100, ai
print("T3 OK：攻击アーツ 施法者+10 / 敌人+5 / 队友不变，飘字 %s"
      % ai.get("diff_hp"))

# ---- T4 大型敌人（3x3 / 100113）免疫牵引 ----
c = make_conn(mob=100113)
efo = B.enemy_first_order(c)
assert B._is_large_enemy(c, efo) is True
assert B._is_large_enemy(c, 0) is False
c.state["enemy_pos"] = {str(efo): (12, 12)}
c.state["player_pos_by_order"] = {"0": (8, 10)}
c.state["player_pos"] = (8, 10)
_orig_dmg = B.player_damage
B.player_damage = lambda *a, **kw: (100, False, 0)
try:
    assert B.on_player_attack(
        c, [json.dumps([1]), json.dumps([efo + 1]),
            json.dumps(132211), json.dumps({"x": 12, "y": 12})])
finally:
    B.player_damage = _orig_dmg
info = last_info(c)
ai = (info.get("attackees_info") or {}).get(str(efo)) or {}
assert "new_position" not in ai, ai
assert c.state["enemy_pos"][str(efo)] == (12, 12), c.state["enemy_pos"]
print("T4 OK：100113（3x3）免疫牵引，位置保持 (12,12)")

# ---- T5 1x1 敌人仍可牵引（功能没被误伤）----
c = make_conn(mob=100204)
efo = B.enemy_first_order(c)
assert B._is_large_enemy(c, efo) is False
c.state["enemy_pos"] = {str(efo): (12, 12)}
c.state["player_pos_by_order"] = {"0": (8, 10)}
c.state["player_pos"] = (8, 10)
_orig_dmg = B.player_damage
B.player_damage = lambda *a, **kw: (100, False, 0)
try:
    assert B.on_player_attack(
        c, [json.dumps([1]), json.dumps([efo + 1]),
            json.dumps(132211), json.dumps({"x": 12, "y": 12})])
finally:
    B.player_damage = _orig_dmg
info = last_info(c)
ai = (info.get("attackees_info") or {}).get(str(efo)) or {}
assert ai.get("new_position") == {"x": 9, "y": 9}, ai
print("T5 OK：1x1 敌人仍被牵引到 (9,9)")

# ---- T6 アーツ发动 attackees=[]：用 103 的目标兜底（アイシクルエッジ）----
c = make_conn(mob=100204)
efo = B.enemy_first_order(c)
c.state["cp"] = {o: 50 for o in range(6)}
pt = {"x": 8, "y": 9}
assert B.on_player_spell(c, [1, 140], [json.dumps(pt)])
pend = B._spelling_get(c, 0)
assert pend and int(pend.get("target")) == efo, pend
_orig_dmg = B.player_damage
B.player_damage = lambda *a, **kw: (120, False, 0)
try:
    # 模拟客户端发动时 attackees=[]（旧实现这里会空挥）
    assert B.on_player_attack(
        c, [json.dumps([1]), json.dumps([]),
            json.dumps(140), json.dumps(pt)])
finally:
    B.player_damage = _orig_dmg
assert c.state["mob_hp"][0] == 4880, c.state["mob_hp"]
info = last_info(c)
ai = (info.get("attackees_info") or {}).get(str(efo)) or {}
assert ai.get("diff_hp") == -120, ai
print("T6 OK：アーツ attackees=[] → 兜底打 103 目标（伤害-120，有飘字）")

# ---- T7 普通攻击点空地（attackees=[]）仍空挥，不自动吸附敌人 ----
c = make_conn(mob=100204)
efo = B.enemy_first_order(c)
c.pushes.clear()
assert B.on_player_attack(
    c, [json.dumps([1]), json.dumps([]),
        json.dumps(8012), json.dumps({"x": 8, "y": 9})])
assert c.state["mob_hp"][0] == 5000, c.state["mob_hp"]
info = last_info(c)
assert info.get("attackees_info") == {}, info
print("T7 OK：普攻空挥不吸附敌人（HP 不变）")

print("ALL OK（wa254）")
