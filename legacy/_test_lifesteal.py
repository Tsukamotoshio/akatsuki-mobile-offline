# -*- coding: utf-8 -*-
"""伤害转换（吸血/吸 EP/CP）自测（2026-10-22 wa177）。

用户实报：新選組・シャーリー的第 4 个主动技能「ブラッディクロス・EX」
（1340141）没有吸血。数据：技能 add status 605（case 1085
DamageConvertToHp，params [2,10] = ValueType Percent / 10%）。

根因：技能 add 一律挂到技能目标 → 605 挂到了敌人身上；而且
_combat_status_mods / 回复结算只认 1081/1082，没接 1085-1087。
本测试锁：
  S1 605 挂在**出手者** pstatus（fresh=True，2 回合），敌人身上没有；
  S2 本次伤害按 10% 回血（5000 → >5000，且不超过上限）；
  S3 1086/1087（EP/CP 转换）按固定值结算。
"""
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
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn():
    c = C({"deploy": [62006], "team_sub": []})
    B.run_auto_battle(c, {"roles": [100128], "uids": ["e1"], "group": 1,
                          "lv": 1, "spds": [16.0], "hps": [100000.0],
                          "atk": 9301, "atk_list": [9301],
                          "hp_override": True})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [10000]
    c.state["cp"] = {0: 100}
    c.state["role_ep"] = {0: 10}
    c.state["mob_hp"] = [100000.0]
    efo = B.enemy_first_order(c)
    for u in c.state["atb"]:
        u[2] = -100 if int(u[0]) == 0 else 100 + int(u[0])
    c.pushes.clear()
    return c, efo


def attack(c, efo, skill):
    strs = [json.dumps([1]), json.dumps([efo + 1]),
            json.dumps(skill), json.dumps({"x": 5, "y": 5})]
    assert B.on_player_attack(c, strs), "技能应成功结算"


# S1/S2：1340141 ブラッディクロス・EX → 自身 605，伤害 10% 回血
c, efo = make_conn()
attack(c, efo, 1340141)
assert c.state["mob_hp"][0] < 100000.0, c.state["mob_hp"]
seq = (c.state.get("pstatus") or {}).get("0") or []
rec = [it for it in seq if int(it.get("id") or 0) == 605]
assert rec, seq
assert int(rec[0].get("case") or 0) == 1085, rec[0]
assert int(rec[0].get("left") or 0) == 2, rec[0]
# fresh 是"挂上那一手不扣"的标记：本次行动结束 _status_tick 已消费掉
assert rec[0].get("fresh") is None, rec[0]
assert c.state["role_hp"][0] > 5000, c.state["role_hp"]
assert c.state["role_hp"][0] <= 10000, c.state["role_hp"]
eseq = (c.state.get("pstatus") or {}).get(str(efo)) or []
assert not [it for it in eseq if int(it.get("id") or 0) == 605], eseq
print("S1/S2 OK：605 挂自身（fresh/2 回合），敌人无 605；伤害 10%% 回血 "
      "HP 5000→%s" % c.state["role_hp"][0])

# S3：1086/1087 固定值转换（Point）——直接调 _combat_status_mods 校验解析
c2, efo2 = make_conn()
p = c2.state.setdefault("pstatus", {}).setdefault("0", [])
p.append({"id": 606, "case": 1086, "left": 2,
          "params": [1, 20, 0, 0, 0, 0]})
p.append({"id": 607, "case": 1087, "left": 2,
          "params": [1, 5, 0, 0, 0, 0]})
m = B._combat_status_mods(c2, 0)
assert m["ep_convert_point"] == 20.0, m
assert m["cp_convert_point"] == 5.0, m
p.append({"id": 605, "case": 1085, "left": 2,
          "params": [2, 10, 0, 0, 0, 0]})
m = B._combat_status_mods(c2, 0)
assert m["lifesteal"] == 10.0, m
print("S3 OK：1085 Percent=10% / 1086 EP 固定 20 / 1087 CP 固定 5")

# S4：敌方 AI 使用 1340141 同样把 605 挂自己并回血
c3 = C({"deploy": [62112], "team_sub": []})
B.run_auto_battle(c3, {"roles": [62006], "uids": ["e"], "group": 1,
                       "lv": 40, "spds": [60.0], "hps": [100000.0],
                       "atk": 1000, "atk_list": [8135], "hp_override": True,
                       "enemy_craft_rate": 1.0, "enemy_art_rate": 0.0})
efo3 = B.enemy_first_order(c3)
c3.state["role_hp"] = [5000]
c3.state["role_hp_max"] = [10000]
c3.state["mob_hp"] = [50000.0]
c3.state.setdefault("cp", {})[efo3] = 200
for u in c3.state["atb"]:
    u[2] = -100 if int(u[0]) == efo3 else 100 + int(u[0])
_o_info2 = B.mob_skill_info
B.mob_skill_info = lambda rid: {"crafts": [1340141], "arts": []}
try:
    c3.pushes.clear()
    assert B.on_action_request(c3), "敌方应出手"
finally:
    B.mob_skill_info = _o_info2
eseq3 = (c3.state.get("pstatus") or {}).get(str(efo3)) or []
rec3 = [it for it in eseq3 if int(it.get("id") or 0) == 605]
assert rec3, eseq3
assert B._combat_status_mods(c3, efo3)["lifesteal"] == 10.0
assert 50000.0 < c3.state["mob_hp"][0] < 100000.0, c3.state["mob_hp"]
assert c3.state["role_hp"][0] < 5000, c3.state["role_hp"]
print("S4 OK：敌方 AI 的 605 也挂自己（lifesteal 10%%），"
      "敌方 HP %s" % c3.state["mob_hp"][0])

print("ALL OK（lifesteal）")
