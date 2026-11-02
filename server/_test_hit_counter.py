# -*- coding: utf-8 -*-
"""wa170 命中率 + MISS 后普攻反击。"""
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
        self.addr = "live"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def last_infos(c):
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


# H1：公式——DEX 命中 / AGL 回避，差 2 点 = 1%
_vals = {0: {12: 63.0, 15: 0.0, 16: 0.0},
         1: {13: 12.0, 17: 0.0, 18: 0.0},
         2: {12: 7.0, 15: 0.0, 16: 0.0},
         3: {13: 65.0, 17: 0.0, 18: 0.0}}
_orig_attr = B._hit_attr
try:
    B._hit_attr = lambda conn, o, a: _vals.get(int(o), {}).get(int(a), 0.0)
    c0 = C()
    assert B.hit_chance_percent(c0, 0, 1) == 100.0
    assert abs(B.hit_chance_percent(c0, 2, 3) - 71.0) < 0.01
    # 补正：命中率 +20% / 回避率 +10% 作用于 DEX/AGL
    _vals[0][16] = 20.0
    _vals[1][18] = 10.0
    assert B.hit_chance_percent(c0, 0, 1) == 100.0
    _vals[0][12] = 20.0
    _vals[1][13] = 20.0
    # 20*1.2=24 vs 20*1.1=22 → 100+(24-22)*0.5=101 → cap 100
    assert B.hit_chance_percent(c0, 0, 1) == 100.0
finally:
    B._hit_attr = _orig_attr
print("H1 OK：命中率公式 DEX/AGL + 补正，clamp 10-100")


# H2：玩家攻击 MISS → 敌人在普攻射程内反击（必中）
def make_conn():
    c = C({"deploy": [62112], "team_sub": []})
    B.run_auto_battle(c, {"roles": [100128], "uids": ["e1"], "group": 1,
                          "lv": 1, "spds": [16.0], "hps": [2000000.0],
                          "atk": 9301, "atk_list": [9301],
                          "hp_override": True})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [2000000.0]
    c.state["cp"] = {0: 100}
    efo = B.enemy_first_order(c)
    px, py = B._order_pos(c, 0)
    c.state.setdefault("enemy_pos", {})[str(efo)] = (px + 1, py)
    c.pushes.clear()
    return c, efo


B._instakill_chance = lambda *a: 0.0
B._status_resisted = lambda *a: False
B._quest_arts_only = lambda conn: False
_orig_roll = B.roll_hit
B.roll_hit = lambda conn, a, d, s=0: (False, 0.0)
try:
    c, efo = make_conn()
    strs = [json.dumps([1]), json.dumps([efo + 1]), json.dumps(1322134),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs), "攻击应成功"
    infos = last_infos(c)
    main = [x for x in infos if int(x.get("skill") or 0) == 1322134][0]
    assert main["attackees_info"][str(efo)]["is_hit"] is False, main
    assert "diff_hp" not in main["attackees_info"][str(efo)], main
    counters = [x for x in infos if int(x.get("skill") or 0) == 9101]
    assert counters, infos
    ci = counters[0]
    assert ci["caster"] == [efo], ci
    assert ci["attackees_info"]["0"]["is_hit"] is True, ci
    assert ci["attackees_info"]["0"]["diff_hp"] < 0, ci
    print("H2 OK：玩家 MISS → 敌方 9101 反击技（必中，玩家掉血）")
finally:
    B.roll_hit = _orig_roll


# H3：不在普攻射程 → 不反击
_orig_roll = B.roll_hit
_orig_pos = B._order_battle_pos
B.roll_hit = lambda conn, a, d, s=0: (False, 0.0)
B._order_battle_pos = lambda conn, o: (0, 0) if int(o) == 0 else (9, 9)
try:
    c, efo = make_conn()
    strs = [json.dumps([1]), json.dumps([efo + 1]), json.dumps(1322134),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs)
    infos = last_infos(c)
    assert not [x for x in infos if int(x.get("skill") or 0) == 9301], infos
    print("H3 OK：距离 > RNG → 不反击")
finally:
    B.roll_hit = _orig_roll
    B._order_battle_pos = _orig_pos


# H4：敌方攻击 MISS → 我方在普攻射程内反击（必中）
_orig_roll = B.roll_hit
_orig_pos = B._order_battle_pos
_orig_choice = None
B.roll_hit = lambda conn, a, d, s=0: (False, 0.0)
B._order_battle_pos = lambda conn, o: (0, 0) if int(o) == 0 else (1, 0)
try:
    c = C({"deploy": [62112], "team_sub": []})
    mobs = B.run_auto_battle(c, {
        "roles": [100128], "uids": ["e1"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [2000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True,
        "enemy_craft_rate": 0.0, "enemy_art_rate": 0.0})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [2000000.0]
    efo = B.enemy_first_order(c)
    for u in c.state.get("atb") or []:
        u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
    c.pushes.clear()
    assert B.on_action_request(c), "敌方应出手"
    infos = last_infos(c)
    main = [x for x in infos if x["caster"] == [efo]][0]
    assert main["attackees_info"]["0"]["is_hit"] is False, main
    counters = [x for x in infos if x["caster"] == [0]
                and int(x.get("skill") or 0) == 8496]
    assert counters, infos
    assert counters[0]["attackees_info"][str(efo)]["diff_hp"] < 0, counters[0]
    print("H4 OK：敌方 MISS → 莉夏 8496「反撃」反击（必中，敌方掉血）")
finally:
    B.roll_hit = _orig_roll
    B._order_battle_pos = _orig_pos


# H5：敌方 MISS 但玩家不在敌方普攻射程 → 我方不反击
# 用非制服莉夏（4405）验证普通角色的射程限制；62112 是全图反击。
_orig_roll = B.roll_hit
_orig_pos = B._order_battle_pos
B.roll_hit = lambda conn, a, d, s=0: (False, 0.0)
B._order_battle_pos = lambda conn, o: (0, 0) if int(o) == 0 else (9, 9)
try:
    c = C({"deploy": [4405], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["e1"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [2000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True,
        "enemy_craft_rate": 0.0, "enemy_art_rate": 0.0})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [2000000.0]
    efo = B.enemy_first_order(c)
    for u in c.state.get("atb") or []:
        u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
    c.pushes.clear()
    assert B.on_action_request(c), "敌方应出手"
    infos = last_infos(c)
    assert not [x for x in infos if x["caster"] == [0]
                and int(x.get("skill") or 0) == 8076], infos
    print("H5 OK：敌方 MISS 且距离 > RNG → 我方不反击")
finally:
    B.roll_hit = _orig_roll
    B._order_battle_pos = _orig_pos


# H6：敌方 MISS → 我方反击击杀最后一只敌人 → EndBattle(true)
_orig_roll = B.roll_hit
_orig_pos = B._order_battle_pos
B.roll_hit = lambda conn, a, d, s=0: (False, 0.0)
B._order_battle_pos = lambda conn, o: (0, 0) if int(o) == 0 else (1, 0)
try:
    c = C({"deploy": [62112], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["e1"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [2000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True,
        "enemy_craft_rate": 0.0, "enemy_art_rate": 0.0})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [1.0]
    efo = B.enemy_first_order(c)
    for u in c.state.get("atb") or []:
        u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
    c.pushes.clear()
    assert B.on_action_request(c), "敌方应出手"
    wins = [p for p in c.pushes if p[1] and p[1][0] == [202]]
    assert wins, "反击击杀后应推 EndBattle(202)"
    assert wins[0][3] and wins[0][3][0][0] == "true", wins[0]
    print("H6 OK：反击击杀 → EndBattle(win=true)")
finally:
    B.roll_hit = _orig_roll
    B._order_battle_pos = _orig_pos


# H7：8496「反撃」自带 status 141 即死 → 反击也能秒杀（爆雷符同款）
_orig_roll = B.roll_hit
_orig_pos = B._order_battle_pos
_orig_ch = B._instakill_chance
B.roll_hit = lambda conn, a, d, s=0: (False, 0.0)
B._order_battle_pos = lambda conn, o: (0, 0) if int(o) == 0 else (1, 0)
B._instakill_chance = lambda *a: 1.0
try:
    c = C({"deploy": [62112], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["e1"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [2000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True,
        "enemy_craft_rate": 0.0, "enemy_art_rate": 0.0})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [2000000.0]
    efo = B.enemy_first_order(c)
    for u in c.state.get("atb") or []:
        u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
    c.pushes.clear()
    assert B.on_action_request(c), "敌方应出手"
    infos = last_infos(c)
    ci = [x for x in infos if x["caster"] == [0]
          and int(x.get("skill") or 0) == 8496][0]
    ai = ci["attackees_info"][str(efo)]
    assert ai["diff_hp"] == -2000000, ai
    ids = [s.get("status", {}).get("id") for s in (ai.get("status") or [])]
    assert 141 in ids, ai
    assert int((c.state.get("mob_hp") or [1])[0]) == 0
    print("H7 OK：莉夏 8496「反撃」即死发动 → HP 归零 + status 141")
finally:
    B.roll_hit = _orig_roll
    B._order_battle_pos = _orig_pos
    B._instakill_chance = _orig_ch


# H8：制服莉夏（62112）反击范围 = 全图（距离 18 也反击）
_orig_roll = B.roll_hit
_orig_pos = B._order_battle_pos
B.roll_hit = lambda conn, a, d, s=0: (False, 0.0)
B._order_battle_pos = lambda conn, o: (0, 0) if int(o) == 0 else (9, 9)
try:
    c = C({"deploy": [62112], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["e1"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [2000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True,
        "enemy_craft_rate": 0.0, "enemy_art_rate": 0.0})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [2000000.0]
    efo = B.enemy_first_order(c)
    for u in c.state.get("atb") or []:
        u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
    c.pushes.clear()
    assert B.on_action_request(c)
    infos = last_infos(c)
    assert [x for x in infos if x["caster"] == [0]
            and int(x.get("skill") or 0) == 8496], infos
    print("H8 OK：制服莉夏全图反击（距离 18 仍用 8496）")
finally:
    B.roll_hit = _orig_roll
    B._order_battle_pos = _orig_pos
# H9：测试战斗怪物属性 DEX/AGL/RNG/MOV 覆盖到 _hit_attr
import game_server as GS
_spec = {"role": 100128, "count": 1, "dex": 99, "agl": 88,
         "rng": 4, "mov": 3}
_mobs = GS._gm_test_mobs(_spec)
c9 = C({"deploy": [62112], "team_sub": [], "battle_mobs": _mobs})
efo9 = B.enemy_first_order(c9)
assert efo9 == 1, efo9
for attr, want in ((12, 99), (13, 88), (14, 4), (11, 3)):
    got = B._hit_attr(c9, efo9, attr)
    assert abs(got - want) < 1e-6, (attr, got, want)
print("H9 OK：测试战斗 DEX/AGL/RNG/MOV 覆盖生效（99/88/4/3）")

# H10：AT Guard 也挡 case1078 固定伤害
c10 = C({"deploy": [62112], "team_sub": []})
hps10 = [1000.0]
hp_after10 = {}
dmg_float10 = {}
r = B._fixed_damage_1078(c10, 0, 1, [6, 5000], 132231,
                         hps10, hp_after10, dmg_float10, guard=True)
assert r == 0 and hps10[0] == 1000.0, (r, hps10)
assert hp_after10.get(1) == 1000.0 and dmg_float10 == {}, \
    (hp_after10, dmg_float10)
print("H10 OK：AT Guard 抵消 case1078 固定伤害（HP 1000 不变）")
print("ALL OK（hit/counter）")
