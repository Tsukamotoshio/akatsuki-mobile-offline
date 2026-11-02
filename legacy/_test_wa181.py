# -*- coding: utf-8 -*-
"""wa181：HP/EP/CP 即时增减（StatusCase 256-261）+ 矩阵口径修正。

R1 _resource_delta 四种 ValueType / Gain-Lose 方向
R2 敌方 HP：GainHp % / LoseHp %（hp_override 10M 不被设计 MaxHp 截断）
R3 我方 HP/EP/CP：加/减/上限钳制
R4 资源 case 不再挂 pstatus（即时结算）
R5 矩阵：即死关闭、资源变化捕获、999908 通过
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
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


def status_for_case(case):
    for sid, meta in B._status_meta().items():
        if int(meta.get("case") or 0) == case and int(meta.get("context") or 0) in (1, 2, 6, 7, 8):
            return int(sid)
    raise AssertionError("no battle-visible status for case %s" % case)


ST = {c: status_for_case(c) for c in (256, 257, 258, 259, 260, 261)}
print("case → status", ST)


def setup(hp=1000.0):
    c = C({"deploy": [62112], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["e"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [hp], "atk": 9301,
        "atk_list": [9301], "hp_override": True, "enemy_cp": 0,
    })
    c.state["role_hp"] = [2500]
    c.state["role_hp_max"] = [5000]
    c.state["role_ep"] = {0: 10}
    c.state["cp"] = {0: 50}
    c.state["pstatus"] = {}
    return c, B.enemy_first_order(c)


def run_adds(c, efo, targets, adds):
    hps = c.state["mob_hp"]
    hp_after = {}
    dmg = {}
    role_upd = {}
    r = B._apply_resource_cases(
        c, 0, targets, efo, adds, hps, hp_after, dmg, role_upd, set())
    return r, hps, hp_after, dmg, role_upd


# R1：ValueType 语义
assert B._resource_delta(1000, 1000, [2, 30, 0, 0, 0, 0], 1) == 300
assert B._resource_delta(1000, 1000, [2, 30, 0, 0, 0, 0], -1) == -300
assert B._resource_delta(500, 1000, [3, 1, 0, 0, 0, 0], -1) == -499
assert B._resource_delta(300, 1000, [4, 50, 0, 0, 0, 0], 1) == 200
assert B._resource_delta(10, 100, [1, 50, 0, 0, 0, 0], 1) == 50
print("R1 OK：Point/Percent/ToPoint/ToPercent")

# R2：敌方 HP（实际上限 = hp_override 的 1000）
c, efo = setup(1000.0)
c.state["mob_hp"][0] = 500
r, hps, hp_after, dmg, ru = run_adds(
    c, efo, [efo], [(ST[256], [2, 30, 0, 0, 0, 0], 1)])
assert hps == [800.0], hps
assert ru[efo]["hp"] == 800, ru
assert r[1] == {efo: 300}, r
c, efo = setup(1000.0)
c.state["mob_hp"][0] = 800
r, hps, hp_after, dmg, ru = run_adds(
    c, efo, [efo], [(ST[257], [2, 100, 0, 0, 0, 0], 1)])
assert hps == [0.0], hps
assert r[0] == 800, r
print("R2 OK：敌方 GainHp 500→800 / LoseHp 800→0")

# R3：我方 HP/EP/CP
c, efo = setup()
r, _, _, _, ru = run_adds(
    c, efo, [0], [(ST[256], [2, 30, 0, 0, 0, 0], 1)])
assert c.state["role_hp"][0] == 4000, c.state["role_hp"]
assert ru[0]["hp"] == 4000, ru
c, efo = setup()
r, _, _, _, ru = run_adds(
    c, efo, [0], [(ST[257], [1, 500, 0, 0, 0, 0], 1)])
assert c.state["role_hp"][0] == 2000, c.state["role_hp"]
c, efo = setup()
r, _, _, _, ru = run_adds(
    c, efo, [0], [(ST[258], [1, 50, 0, 0, 0, 0], 1)])
assert c.state["role_ep"][0] == 60, c.state["role_ep"]
c, efo = setup()
r, _, _, _, ru = run_adds(
    c, efo, [0], [(ST[260], [1, 40, 0, 0, 0, 0], 1)])
assert c.state["cp"][0] == 90, c.state["cp"]
c, efo = setup()
r, _, _, _, ru = run_adds(
    c, efo, [0], [(ST[261], [1, 20, 0, 0, 0, 0], 1)])
assert c.state["cp"][0] == 30, c.state["cp"]
c, efo = setup()
r, _, _, _, ru = run_adds(
    c, efo, [0], [(ST[259], [1, 5, 0, 0, 0, 0], 1)])
assert c.state["role_ep"][0] == 5, c.state["role_ep"]
print("R3 OK：我方 HP/EP/CP 增减与钳制")

# R4：资源 case 不进 pstatus（前面 run_adds 只看 helper；这里过一遍攻击路径）
c, efo = setup(10000000.0)
c.state["role_hp"] = [2500]
c.state["role_hp_max"] = [5000]
c.state["player_pos_by_order"] = {"0": (0, 0)}
c.state["player_pos"] = (0, 0)
c.state["enemy_pos"] = {str(efo): (5, 0)}
B.roll_hit = lambda *a, **k: (True, 100)
B._status_resisted = lambda *a, **k: False
B.INSTAKILL_CHANCE = 0.0
ok = B.on_player_attack(c, [
    json.dumps([1]), json.dumps([efo + 1]), json.dumps(999908),
    json.dumps({"x": 5, "y": 0})])
assert ok
assert int(c.state["mob_hp"][0]) == 0, c.state["mob_hp"]
assert not any(int(x.get("id")) == 25
               for x in (c.state.get("pstatus") or {}).get(str(efo), [])), \
    c.state.get("pstatus")
print("R4 OK：999908 扣血到 0，且不残留 LoseHp 状态")

# R5：矩阵对 999908 不再报失败（并关闭随机即死）
import char_skill_matrix as M  # noqa: E402
import passive_audit as PA  # noqa: E402
PA._SAVE = json.load(open(os.path.join(HERE, "save_state.json"),
                          encoding="utf-8"))
act = M._run_skill(99997, 999908)
assert act.get("res", {}).get("hp"), act
exp = M._expect(99997, 999908)
assert M._check(99997, 999908, exp, act) == [], M._check(99997, 999908, exp, act)
print("R5 OK：矩阵 999908 res=%s，check 通过" % act["res"]["hp"])

print("ALL OK（wa181）")
