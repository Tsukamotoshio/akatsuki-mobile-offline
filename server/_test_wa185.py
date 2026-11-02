# -*- coding: utf-8 -*-
"""wa185：敌对全体被动目标侧修正。

120791 公女の輝き（敵全体 / 戦闘開始時）：
  - 玩家自身不能吃到 STR/ATS-25%（旧实现把它算成自身 debuff）；
  - 敌方每只应获得 9611(517 STR-25%) / 9612(521 ATS-25%) /
    9610(1080 会心伤害-50%)。
"""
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
        self.addr = "wa185"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = C({"deploy": [536], "team_sub": []})
B.run_auto_battle(c, {
    "roles": [100128], "uids": ["wa185"], "group": 1, "lv": 1,
    "spds": [16.0], "hps": [10000000.0], "atk": 9301,
    "atk_list": [9301], "hp_override": True, "enemy_cp": 0,
})
efo = B.enemy_first_order(c)
c.state["passive_fx"] = {"roles": {}, "auras": []}
c.state["passive_status_params"] = {}
c.state["pstatus"] = {}
c.state["role_hp"] = [10000]
c.state["role_hp_max"] = [10000]

orig = B._passive_skill_ids
B._passive_skill_ids = lambda conn, r: [120791]
try:
    B.passive_inject(c)
finally:
    B._passive_skill_ids = orig

flat, pct = B._attr_mods(c, 0)
assert int(pct.get(6) or 0) == 0, pct
assert int(pct.get(8) or 0) == 0, pct
print("C1 玩家自身不受 STR/ATS-25% OK")

flat_e, pct_e = B._attr_mods(c, efo)
assert int(pct_e.get(6) or 0) == -25, pct_e
assert int(pct_e.get(8) or 0) == -25, pct_e
print("C2 敌方 STR/ATS -25% OK")

cm = B._combat_status_mods(c, efo)
assert int(cm.get("crit_extra") or 0) == -50, cm
print("C3 敌方会心伤害 -50% OK")

ids = [int(it.get("id") or 0)
       for it in (c.state.get("pstatus") or {}).get(str(efo), [])]
assert 9610 in ids and 9611 in ids and 9612 in ids, ids
print("C4 敌方 pstatus 状态登记 OK")

print("ALL OK（wa185）")
