# -*- coding: utf-8 -*-
"""玩家战技/S技 CP 消耗自测（wa161）。

C1 战技（132231 爆雷符 SPⅣ）cost=20：CP 100 → 80（消耗）→ 90（命中+10）
C2 S技（1322162 幻月の舞・SPⅡ）cost_type=1/100%：CP 90 → 0 → 10
C2b 同上，CP 154 → 0（S技消耗**当前全部 CP**）→ 10（命中+10）
C2c S技也属于战技 → 带微笑时 154 → 0（消耗）→ 10（命中）→ 40（微笑+30）
C3 普攻（8076）不扣 CP：CP 0 → 10（命中+10）
C4 アーツ（220 スパークル，expend=2）不扣 CP，只扣 EP：CP 10 → 20（命中+10）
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
    c = C({"deploy": [2505], "team_sub": []})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1,
            "lv": 1, "spds": [16.0], "hps": [2000000.0],
            "atk": 9301, "atk_list": [9301], "hp_override": True}
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [2000000.0]
    c.state["cp"] = {0: 100}
    efo = B.enemy_first_order(c)
    c.pushes.clear()
    return c, efo


def attack(c, skill, efo, is_spell=False):
    c.pushes.clear()
    strs = [json.dumps([1]), json.dumps([efo + 1]), json.dumps(skill),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs, is_spell=is_spell), skill
    return c.state["cp"][0]


def last_infos(c):
    """取最后一次 225 SkillPolling 里的 BattleAttackInfo 列表。"""
    for _, u32, s32, strs in reversed(c.pushes):
        if not (s32 and s32[0] and s32[0][0] == B.POLLING_END
                and strs and strs[0]):
            continue
        slots = strs[0]
        if slots[0] == "1" and len(slots) == 1:
            continue
        raw = slots[0] if slots[0] != "[]" else slots[1]
        return json.loads(raw)
    return []


# 避免爆雷符即死干扰
B._instakill_chance = lambda *a: 0.0
B._status_resisted = lambda *a: False
B._quest_arts_only = lambda conn: False

c, efo = make_conn()
assert B._cp_skill_cost(132231) == 20
cp = attack(c, 132231, efo)
assert cp == 90, ("战技 CP 100-20+10=90", cp)
_infos = last_infos(c)
assert len(_infos) == 1, _infos
_main = _infos[0]
assert _main["cost_update"]["role_update"]["0"]["cp"] == 80, _main
assert _main["roles_data_update"]["role_update"]["0"]["cp"] == 90, _main
print("C1 OK：战技 132231 cost20 → CP 100→80（cost_update）→90（命中+10）")

assert B._cp_skill_cost(1322162) == 100
assert B._cp_skill_charge(c, 0, 1322162) == 90, B._cp_skill_charge(
    c, 0, 1322162)
cp = attack(c, 1322162, efo)
assert cp == 10, ("S技 cost_type=1 → 当前 CP 全消耗后命中+10", cp)
print("C2 OK：S技 1322162 cost_type=1/100% → CP 90→0→10")

c.state["cp"][0] = 154
assert B._cp_skill_charge(c, 0, 1322162) == 154
cp = attack(c, 1322162, efo)
assert cp == 10, ("S技 154 → 0 → 命中+10", cp)
print("C2b OK：S技 1322162 → CP 154→0→10")

# C2c：S技也属于战技 → 带微笑时 S技消耗全部 CP、命中+10、微笑+30
c.state.setdefault("pstatus", {})["0"] = [
    {"id": 12332, "case": 1068, "params": [4, 0, 0, 0, 0, 0],
     "left": 3, "dmg": 500}]
c.state["cp"][0] = 154
cp = attack(c, 1322162, efo)
assert cp == 40, ("S技属于战技 → 154→0→10→40", cp)
_infos = last_infos(c)
assert len(_infos) == 2, _infos
_main, _smile = _infos
assert _main["cost_update"]["role_update"]["0"]["cp"] == 0, _main
assert _main["roles_data_update"]["role_update"]["0"]["cp"] == 10, _main
assert _smile["skill"] == 100000, _smile
assert _smile["roles_data_update"]["role_update"]["0"]["cp"] == 40, _smile
_it = _smile["attackees_info"]["0"]
assert _it["show_cp_diff"] is True and _it["diff_cp"] == 30, _it
c.state["pstatus"]["0"] = []
print("C2c OK：S技属于战技 → 154→0（cost_update）→10（主攻击）"
      "→40（微笑 info，飘+30）")

c.state["cp"][0] = 0          # C2c 留下 40，先归零再验证普攻 +10
cp = attack(c, 8076, efo)
assert cp == 10, ("普攻 +10", cp)
print("C3 OK：普攻 8076 → CP 0→10")

ep0 = B._ep_get(c, 0)
cp = attack(c, 220, efo, is_spell=True)
assert cp == 20, ("アーツ +10，不扣 CP", cp)
ep1 = int((c.state.get("role_ep") or {}).get(0) or 0)
assert ep1 == max(0, ep0 - 20), ("アーツ 220 应扣 EP 20", ep0, ep1)
print("C4 OK：アーツ 220 → CP 10→20，EP %d→%d" % (ep0, ep1))
print("ALL OK（C1-C4）")
