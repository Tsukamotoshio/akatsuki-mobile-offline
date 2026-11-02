# -*- coding: utf-8 -*-
"""wa182：数值审计工具冒烟测试（只跑 62112 一组，避免全量耗时）。"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import skill_numeric_audit as NA  # noqa: E402
import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

# HP 消耗（EnExpend.HP=3）：122451 cost30 cost_type=2 → 最大 HP 的 30%
c = NA.C({"deploy": [62112], "team_sub": []})
B.run_auto_battle(c, {
    "roles": [100128], "uids": ["hp-cost"], "group": 1, "lv": 1,
    "spds": [16.0], "hps": [10000000.0], "atk": 9301,
    "atk_list": [9301], "hp_override": True, "enemy_cp": 0,
})
efo = B.enemy_first_order(c)
c.state["role_hp"] = [1000]
c.state["role_hp_max"] = [2000]
assert B._hp_skill_charge(c, 0, 122451) == 600, \
    B._hp_skill_charge(c, 0, 122451)
c.state["player_pos_by_order"] = {"0": (0, 0)}
c.state["player_pos"] = (0, 0)
c.state["enemy_pos"] = {str(efo): (5, 0)}
c.state["pstatus"] = {}
B.roll_hit = lambda *a, **k: (True, 100)
B._status_resisted = lambda *a, **k: False
B.INSTAKILL_CHANCE = 0.0
assert B.on_player_attack(c, [
    json.dumps([1]), json.dumps([efo + 1]), json.dumps(122451),
    json.dumps({"x": 5, "y": 0})])
assert c.state["role_hp"][0] == 400, c.state["role_hp"]
print("HP 消耗 OK：1000 → 400（30% MaxHp），122451")

r = NA.run([62112])
assert r["skills"] > 0, r
assert not r["data"], r["data"][:5]
assert not r["formula"], r["formula"][:5]
assert not r["sensitivity"], r["sensitivity"][:5]
assert not r["resource"], r["resource"][:5]
print("数值审计冒烟 OK：%d 组 / %d 技能（62112）"
      % (r["groups"], r["skills"]))
print("ALL OK（wa182）")
