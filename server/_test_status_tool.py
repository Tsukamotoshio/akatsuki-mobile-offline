# -*- coding: utf-8 -*-
"""wa170 独立状态工具：指定单人 / 我方 / 护盾实际生效。"""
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


def count(c, code):
    return sum(1 for p in c.pushes if p[1] and p[1][0] == [code])


def battle_conn(n=3):
    c = C()
    B.run_auto_battle(c, {"roles": [100128] * n,
                          "uids": ["e%d" % i for i in range(n)],
                          "group": 1, "lv": 1,
                          "spds": [16.0] * n, "hps": [100000.0] * n,
                          "atk": 9301, "atk_list": [9301] * n,
                          "hp_override": True})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [100000.0] * n
    c.pushes.clear()
    return c, B.enemy_first_order(c)


# T1：指定单人 Order0（我方）→ 只有 Order0 挂上，敌人不受影响
c, efo = battle_conn(2)
orders = B.gm_apply_status(c, 101, 5, orders=[0])
assert orders == [0], orders
assert 101 in [x["id"] for x in c.state["pstatus"]["0"]], \
    c.state["pstatus"]["0"]
assert all(101 not in [x["id"] for x in c.state["pstatus"].get(str(o), [])]
           for o in (efo, efo + 1))
assert count(c, 513) == 1, count(c, 513)
print("T1 OK：指定单人 Order0 → 只挂我方 Order0")

# T2：ally 全体 / enemy 全体分别命中正确阵营
c.pushes.clear()
assert B.gm_apply_status(c, 107, 2, side="ally") == [0]
assert B.gm_apply_status(c, 108, 2, side="enemy") == [efo, efo + 1]
ids0 = [x["id"] for x in c.state["pstatus"]["0"]]
assert 101 in ids0 and 107 in ids0, ids0
for o in (efo, efo + 1):
    ids = [x["id"] for x in c.state["pstatus"][str(o)]]
    assert ids == [108], ids
print("T2 OK：ally/enemy 全体目标正确")

# T3：gm_battle_targets 名单（我方 1 + 敌方 2，Order 连续）
t = B.gm_battle_targets(c)
assert t["in_battle"] is True and t["efo"] == 1, t
assert [x["order"] for x in t["targets"]] == [0, efo, efo + 1]
assert [x["side"] for x in t["targets"]] == ["ally", "enemy", "enemy"]
assert t["targets"][0]["name"], t["targets"][0]
print("T3 OK：gwho 名单 Order/side/name 正确")

# T4：物理盾 86 挡物理、不挡魔法；次数递减
c = C({"deploy": [62112], "team_sub": [], "role_hp": [5000],
       "role_hp_max": [5000]})
c.state["pstatus"] = {"0": []}
B.gm_apply_status(c, 86, 2, orders=[0])
d1, _ = B._apply_player_damage(c, 0, 500, magic=False)
assert d1 == 0, d1
rec = c.state["pstatus"]["0"][0]
assert rec["left"] == 1, rec
d2, _ = B._apply_player_damage(c, 0, 500, magic=True)
assert d2 == 500, d2
assert c.state["pstatus"]["0"][0]["left"] == 1
print("T4 OK：物理盾 86 挡物理、不挡魔法，次数 -1")

# T5：全伤害盾 769（8037）同时挡物理/魔法，用尽后 514
c = C({"deploy": [62112], "team_sub": [], "role_hp": [5000],
       "role_hp_max": [5000]})
c.state["pstatus"] = {"0": []}
B.gm_apply_status(c, 8037, 2, orders=[0])
c.pushes.clear()
assert B._apply_player_damage(c, 0, 500, magic=False)[0] == 0
assert B._apply_player_damage(c, 0, 500, magic=True)[0] == 0
assert count(c, 514) == 1, count(c, 514)
assert not c.state["pstatus"]["0"]
print("T5 OK：全伤害盾 8037 挡物理+魔法，2 次用尽 514")

# T6：敌方物理盾 86 让 player_damage 归 0；魔法技能不受影响
c, efo = battle_conn(1)
B.gm_apply_status(c, 86, 1, side="enemy")
phys = magic = None
for k, v in B._battle_meta().items():
    try:
        if float(v[0]) < 100:
            continue
        if len(v) > 1 and v[1]:
            magic = magic or int(k)
        else:
            phys = phys or int(k)
    except (TypeError, ValueError, IndexError):
        continue
assert phys and magic
assert B.player_damage(c, 0, phys, efo)[0] == 0
assert B.player_damage(c, 0, magic, efo)[0] > 0
print("T6 OK：敌方物理盾 86 → 物理 0 伤害，魔法正常")

print("ALL OK（status tool / shields）")
