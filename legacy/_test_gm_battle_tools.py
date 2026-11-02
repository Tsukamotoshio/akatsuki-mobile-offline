# -*- coding: utf-8 -*-
"""③⁸⁶ GM 测试战斗属性设定 + 固定物理/魔法伤害自测。

覆盖：
  G1 _gm_test_mobs 把 spec 的 def/adf 写进每只怪的 defs/adfs；
  G2 gm_fixed_damage 敌方目标：扣固定值 + 225 飘字 + role_update；
  G3 敌方击杀：HP 归零 + 202 EndBattle；
  G4 gm_fixed_damage 我方魔法：魔法攻撃無効 → 0 伤害、HP 不动；
  G5 我方物理：正常扣血 + 225 飘字；
  G6 不在战斗时拒绝执行。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import game_server as GS

ROSTER = [2505, 302, 62112, 62006]


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob_hp=50000.0, spd=16.0):
    c = FakeConn({})
    c.state["deploy"] = list(ROSTER)
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1,
            "lv": 1, "spds": [spd], "hps": [mob_hp],
            "atk": 9301, "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.state["passive_fx"] = {}
    c.state["pstatus"] = {}
    c.pushes.clear()
    return c


def last_info(c):
    out = []
    for _mod, u32, s32, strs in c.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if len(slots) == 1:
                continue
            raw = slots[1] if slots[0] == "[]" else slots[0]
            try:
                out = json.loads(raw)
            except ValueError:
                pass
    return out[0] if out else {}


def has_cmd(c, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in c.pushes)


def has_attr(c, order, attr, value):
    for p in c.pushes:
        if p[1] and p[1][0] and p[1][0][0] == 224:
            s = p[2] and p[2][0]
            if s == [int(order), int(attr), int(value)]:
                return True
    return False


# G1：属性设定
spec = {"role": 7507, "hp": 12345, "spd": 40.5, "def": 111, "adf": 222,
        "atk": 9301, "scraft": 0, "lv": 7, "count": 2, "enemy_cp": 88,
        "enemy_art_rate": 0.5, "enemy_craft_rate": 0.75}
mobs = GS._gm_test_mobs(spec)
assert mobs["hps"] == [12345.0, 12345.0], mobs
assert mobs["spds"] == [40.5, 40.5], mobs
assert mobs["defs"] == [111.0, 111.0], mobs
assert mobs["adfs"] == [222.0, 222.0], mobs
assert mobs["atk_list"] == [9301, 9301], mobs
assert mobs["lv"] == 7 and mobs["enemy_cp"] == 88, mobs
assert mobs["enemy_art_rate"] == 0.5, mobs
assert mobs["enemy_craft_rate"] == 0.75, mobs
print("G1 OK：spec role/hp/spd/def/adf/atk/lv/count/cp/art/craft 全部生效")

# G2：固定伤害（敌方）
c = make_conn(50000.0)
ok, det = B.gm_fixed_damage(c, 1234, magic=False, target="enemy")
assert ok, det
assert c.state["mob_hp"][0] == 50000 - 1234, c.state["mob_hp"]
info = last_info(c)
t = B.enemy_first_order(c)
item = info["attackees_info"][str(t)]
assert item["diff_hp"] == -1234 and item["show_hp_diff"], item
rdu = info["roles_data_update"]["role_update"][str(t)]
assert rdu["hp"] == 50000 - 1234, rdu
# ③⁸⁷：血条直更 224 Hp=1 + 出手技能用 caster 的 _commonAtk（2505=8035）
assert has_attr(c, t, 1, 50000 - 1234), "应推 224 HP 直更"
assert int(info["skill"]) == 8035, info.get("skill")
print("G2 OK：敌方固定伤害 1234（HP 50000→%s，飘字 -1234，224+skill %s）"
      % (c.state["mob_hp"][0], info["skill"]))

# G3：固定伤害击杀 → 202
c = make_conn(500.0)
ok, det = B.gm_fixed_damage(c, 999, magic=False, target="enemy")
assert ok and c.state["mob_hp"][0] == 0, (ok, det, c.state)
assert has_cmd(c, B.C2_END_BATTLE), "击杀应推 202 EndBattle"
print("G3 OK：敌方 500 HP 被 999 固定伤害击倒（202）")

# G4：我方魔法 + 魔法攻撃無効
c = make_conn(50000.0)
c.state["passive_fx"] = {"roles": {"0": {
    "magic_null_left": 2, "magic_null_turns": 7, "magic_null_add": 0}}}
hp0 = c.state["role_hp"][0]
ok, det = B.gm_fixed_damage(c, 1500, magic=True, target="self")
assert ok, det
assert c.state["role_hp"][0] == hp0, (det, c.state["role_hp"][0], hp0)
info = last_info(c)
assert info["attackees_info"]["0"]["diff_hp"] == 0, info
assert c.state["passive_fx"]["roles"]["0"]["magic_null_left"] == 1
print("G4 OK：我方魔法 1500 被「魔法攻撃無効」抵消（HP %s 不变）" % hp0)

# G5：我方物理正常扣血
c = make_conn(50000.0)
hp0 = c.state["role_hp"][0]
ok, det = B.gm_fixed_damage(c, 1500, magic=False, target="self")
assert ok, det
assert c.state["role_hp"][0] == hp0 - 1500, (det, c.state["role_hp"][0])
info = last_info(c)
assert info["attackees_info"]["0"]["diff_hp"] == -1500, info
assert has_attr(c, 0, 1, hp0 - 1500), "我方应推 224 HP 直更"
print("G5 OK：我方物理固定 1500（HP %s→%s，224 直更）"
      % (hp0, c.state["role_hp"][0]))

# G6：不在战斗
c2 = FakeConn({})
ok, det = B.gm_fixed_damage(c2, 1000, magic=False, target="enemy")
assert not ok and "不在战斗" in det, (ok, det)
print("G6 OK：非战斗状态拒绝执行（%s）" % det)

# G7：spec STR/ATS 进 mobs
mobs2 = GS._gm_test_mobs({"role": 7507, "count": 2, "str": 123, "ats": 456})
assert mobs2["strs"] == [123.0, 123.0], mobs2
assert mobs2["atss"] == [456.0, 456.0], mobs2
print("G7 OK：spec STR/ATS 进 mobs（strs/atss）")

# G8：固定伤害模式——我方攻击固定 777
c = make_conn()
efo = B.enemy_first_order(c)
c.state["fixed_damage"] = {"self": 777}
c.state["passive_fx"] = {}
c.state["pstatus"] = {}
c.state["at_bonus_queue"] = [2, 2, 2, 2]
c.state.pop("at_bonus_done_order", None)
c.pushes.clear()
strs = [json.dumps([1]), json.dumps([efo + 1]),
        json.dumps(8012), json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c, strs)
info = last_info(c)
assert info["attackees_info"][str(efo)]["diff_hp"] == -777, info
assert c.state["mob_hp"][0] == 50000 - 777, c.state["mob_hp"]
print("G8 OK：fixmode self 777 → 普攻固定 777")

# G9：固定伤害模式——敌方アーツ固定 500
c = make_conn()
c.state["at_bonus_queue"] = [2, 2, 2, 2]
B._enemy_art_fire(c, B.enemy_first_order(c), 1142, [0], (7, 4))
hp_no_mode = c.state["role_hp"][0]
c = make_conn()
c.state["fixed_damage"] = {"enemy": 500}
c.state["at_bonus_queue"] = [2, 2, 2, 2]
B._enemy_art_fire(c, B.enemy_first_order(c), 1142, [0], (7, 4))
assert c.state["role_hp"][0] == 5000 - 500, c.state["role_hp"][0]
print("G9 OK：fixmode enemy 500 → 敌方アーツ固定 500（无模式时 %s）"
      % (5000 - hp_no_mode))

# G9b：固定伤害模式——敌方抢S（割り込みS技）同样固定 500
c = make_conn()
c.state["fixed_damage"] = {"enemy": 500}
c.state["at_bonus_queue"] = [2, 2, 2, 2]
_efo = B.enemy_first_order(c)
_info = B._interrupt_info(c, _efo, 1142)
for _t in B._alive_player_orders(c):
    assert _info["attackees_info"][str(_t)]["diff_hp"] == -500, _info
print("G9b OK：fixmode enemy 500 → 敌方抢S固定 500")

# G10：敌方 debuff 进 pstatus + 513（不再被下一个攻击包清掉）
# 2026-10-25：技能 5 是自身/队伍向（cast=63），不适合验证"敌方 debuff"；
# 改用真实敌方妨害 コバルトスフィア 164（power=0、附封魔 105 + ADF-25% 123），
# 顺便核对辅助技不造成伤害。
c = make_conn()
efo = B.enemy_first_order(c)
c.state["battle_mobs"]["resist"] = {"105": 0, "123": 0}
c.state["passive_fx"] = {}
c.state["pstatus"] = {}
c.state["at_bonus_queue"] = [2, 2, 2, 2]
c.state.pop("at_bonus_done_order", None)
c.pushes.clear()
c.state["mob_hp"] = [50000.0]
_mob_hp0 = c.state["mob_hp"][0]
strs = [json.dumps([1]), json.dumps([efo + 1]),
        json.dumps(164), json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c, strs)
seq = (c.state.get("pstatus") or {}).get(str(efo)) or []
assert any(int(it.get("id") or 0) == 105 for it in seq), seq
p513 = [p for p in c.pushes
        if p[1] and p[1][0] and p[1][0][0] == 513]
assert p513, "敌方 debuff 应推 S_STATUS 513"
assert any("t-100128" in "".join(p[3][0] if p[3] else [])
           for p in p513), p513
assert c.state["mob_hp"][0] == _mob_hp0, c.state["mob_hp"]
print("G10 OK：コバルトスフィア 164 无伤害 + 封魔进 pstatus + 513（%d 条）"
      % len(p513))

print("ALL OK — GM 测试战斗属性 / 固定伤害 / 固定模式 / 敌方 debuff")
