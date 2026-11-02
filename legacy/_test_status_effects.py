# -*- coding: utf-8 -*-
"""wa172 基础异常状态实装 + 图标按被异常者行动回卷。"""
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


def battle(n=1):
    c = C()
    B.run_auto_battle(c, {"roles": [100128] * n,
                          "uids": ["e%d" % i for i in range(n)],
                          "group": 1, "lv": 1,
                          "spds": [16.0] * n, "hps": [1000.0] * n,
                          "atk": 9301, "atk_list": [9301] * n,
                          "hp_override": True})
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [1000.0] * n
    efo = B.enemy_first_order(c)
    return c, efo


# T1：GM 下发不是 fresh；被异常者第一次行动就 -1，并推 515
c, efo = battle()
B.gm_apply_status(c, 101, 3, orders=[efo])
rec = [x for x in c.state["pstatus"][str(efo)] if x["id"] == 101][0]
assert rec["left"] == 3 and rec["fresh"] is False, rec
c.pushes.clear()
B._status_tick(c, efo)
rec = [x for x in c.state["pstatus"][str(efo)] if x["id"] == 101][0]
assert rec["left"] == 2, rec
assert count(c, 515) == 1, count(c, 515)
print("T1 OK：GM 异常 3 回合 → 被异常者行动一次变 2，515×1")

# T2：暗闇（case 1043）命中率 -30
_orig_attr = B._hit_attr
try:
    B._hit_attr = lambda conn, o, a: 100.0 if int(a) in (12, 13) else 0.0
    c, efo = battle()
    assert B.hit_chance_percent(c, 0, efo) == 100.0
    B.gm_apply_status(c, 106, 3, orders=[0])
    assert abs(B.hit_chance_percent(c, 0, efo) - 70.0) < 0.01
    print("T2 OK：暗闇命中率 -30（100→70）")
finally:
    B._hit_attr = _orig_attr

# T3：毒 8% / 炎伤 8% / 冻结 6%，在**被异常者行动结束**时各一次
c, efo = battle()
c.state["mob_hp"] = [1000.0]
B.gm_apply_status(c, 101, 3, orders=[efo])
B.gm_apply_status(c, 102, 3, orders=[efo])
B.gm_apply_status(c, 103, 3, orders=[efo])
c.state["at_bonus_turn_seq"] = 7
c.pushes.clear()
# wa179b：DoT 按**最大 HP**算；测试单位的设计 MaxHp 不一定是 1000，
# 从 _enemy_base_attrs 取真实上限，别把 760 写死。
_mx = int(B._enemy_base_attrs(c, efo).get(2) or 1000)
_pcts = (B.STATUS_DOT_PCT[1046], B.STATUS_DOT_PCT[1047],
         B.STATUS_DOT_PCT[1048])
_dmg = sum(max(1, int(round(_mx * p / 100.0))) for p in _pcts)
_exp = max(1, 1000 - _dmg)
B._status_tick(c, efo)
assert int(c.state["mob_hp"][0]) == _exp, (c.state["mob_hp"], _mx, _dmg)
assert count(c, 224) >= 1, count(c, 224)   # 血条直接更新
assert B._status_has_case(c, efo, 1048)
assert B._action_block_status(c, efo)[0] == 1048
print("T3 OK：行动结束毒%s%%+炎伤%s%%+冻结%s%%（MaxHp %d，1000→%d，224 更新）；"
      "冻结仍无法行动" % (_pcts[0], _pcts[1], _pcts[2], _mx, _exp))

# T4：封技/封魔/气绝/睡眠/冻结/石化 → 213 旗标
c, efo = battle()
assert B.gm_apply_status(c, 104, 3, orders=[0]) == [0]   # BanCrafts
d = B._role_flag_dict(c, 0)
assert d["2"] == 1, d
B.gm_apply_status(c, 105, 3, orders=[0])                # BanArts
d = B._role_flag_dict(c, 0)
assert d["1"] == 1, d
B.gm_apply_status(c, 108, 1, orders=[0])                # 气绝
assert B._role_flag_dict(c, 0)["5"] == 1
print("T4 OK：封技/封魔/气绝 → RoleStatusFlag 2/1/5")

# T5：睡眠受实际伤害解除
c, efo = battle()
B.gm_apply_status(c, 107, 3, orders=[0])
assert B._status_has_case(c, 0, 1045)
c.pushes.clear()
d, _ = B._apply_player_damage(c, 0, 500, magic=False)
assert d > 0
assert not B._status_has_case(c, 0, 1045)
assert count(c, 514) == 1, count(c, 514)
print("T5 OK：睡眠受击解除（514）")

# T6：挑発强制敌方打我方的施加者
c, efo = battle(2)
B.gm_apply_status(c, 703, 2, orders=[efo])
# GM 的 src=0，手动改成玩家 Order0 模拟技能施加
for it in c.state["pstatus"][str(efo)]:
    if it["case"] == 1088:
        it["src"] = 0
assert B._pick_player_target(c, efo) == 0
print("T6 OK：挑発 case1088 → 敌方强制攻击施加者 Order0")

# T7：混乱 → 普攻队友（玩家打玩家）
import random as _rnd

c = C({"deploy": [62112, 2505], "team_sub": []})
B.run_auto_battle(c, {"roles": [100128], "uids": ["e"], "group": 1, "lv": 1,
                      "spds": [16.0], "hps": [1000.0], "atk": 9301,
                      "atk_list": [9301], "hp_override": True})
c.state["role_hp"] = [5000, 5000]
c.state["role_hp_max"] = [5000, 5000]
B.gm_apply_status(c, 109, 3, orders=[0])          # 混乱 case1042
_o_dmg = B._confused_damage
_o_choice = _rnd.choice
B._confused_damage = lambda *a: 100
_rnd.choice = lambda seq: "ally" if ("ally" in seq and "move" in seq) \
    else seq[0]
try:
    assert B._confused_act(c, 0)
    rh = c.state["role_hp"]
    assert rh[1] == 4900 and rh[0] == 5000, rh
    print("T7 OK：混乱 → 普攻队友（Order1 5000→4900）")
finally:
    B._confused_damage = _o_dmg
    _rnd.choice = _o_choice

# T8：混乱 → 只移动到随机位置
c = C({"deploy": [62112, 2505], "team_sub": []})
B.run_auto_battle(c, {"roles": [100128], "uids": ["e"], "group": 1, "lv": 1,
                      "spds": [16.0], "hps": [1000.0], "atk": 9301,
                      "atk_list": [9301], "hp_override": True})
c.state["role_hp"] = [5000, 5000]
c.state["role_hp_max"] = [5000, 5000]
B.gm_apply_status(c, 109, 3, orders=[0])
_o_choice = _rnd.choice
_o_randint = _rnd.randint
_rnd.choice = lambda seq: "move" if "move" in seq else seq[0]
_rnd.randint = lambda a, b: 5
try:
    c.pushes.clear()
    assert B._confused_act(c, 0)
    assert any(p[1] and p[1][0] == [206] for p in c.pushes), c.pushes
    assert c.state["player_pos_by_order"]["0"] == (5, 5)
    print("T8 OK：混乱 → 只移动到随机位置 (5,5)")
finally:
    _rnd.choice = _o_choice
    _rnd.randint = _o_randint

# T9：混乱的敌人 → 普攻另一个敌人
c, efo = battle(2)
c.state["mob_hp"] = [1000.0, 1000.0]
B.gm_apply_status(c, 109, 3, orders=[efo])
_o_dmg = B._confused_damage
_o_choice = _rnd.choice
B._confused_damage = lambda *a: 100
_rnd.choice = lambda seq: "ally" if ("ally" in seq and "move" in seq) \
    else seq[0]
try:
    assert B._confused_act(c, efo)
    assert int(c.state["mob_hp"][1]) == 900, c.state["mob_hp"]
    print("T9 OK：混乱的敌人 → 普攻队友敌人（1000→900）")
finally:
    B._confused_damage = _o_dmg
    _rnd.choice = _o_choice

# T10：常驻被动里的 case1042（諜報 11902）不是混乱，不能强制随机行动
c, efo = battle()
c.state["passive_status_params"] = {
    ("role-local-62112", 11902): [1, 0, 0, 0, 0, 0]}
assert not B._status_has_case(c, 0, 1042)
print("T10 OK：被动 11902(case1042) 不触发混乱")

# T11：封技（case 1024）连普攻也封印（text 75543 官方说明）
import json as _json
c, efo = battle()
B.gm_apply_status(c, 104, 3, orders=[0])
c.pushes.clear()
_strs = [_json.dumps([1]), _json.dumps([efo + 1]),
         _json.dumps(8076), _json.dumps({"x": 5, "y": 5})]
assert B.on_player_attack(c, _strs)
assert count(c, 207) >= 1, c.pushes
assert count(c, 203) == 0 and count(c, 225) == 0, c.pushes
print("T11 OK：我方封技下普攻也被拦（207 待機，不推 203/225）")

# T12：敌方 AI 封技下不会普攻；没有アーツ就待機
c, efo = battle()
B.gm_apply_status(c, 104, 3, orders=[efo])
for u in c.state["atb"]:
    u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
_o_info = B.mob_skill_info
B.mob_skill_info = lambda rid: {"arts": [], "crafts": []}
try:
    c.pushes.clear()
    assert B.on_action_request(c)
    assert count(c, 207) >= 1, c.pushes
    assert count(c, 203) == 0 and count(c, 225) == 0, c.pushes
finally:
    B.mob_skill_info = _o_info
print("T12 OK：敌方封技下不再普攻（207 待機）")

# T13：战斗外 context（3/4/5）的同 case 状态换算成战斗版，避免"有 FX 无图标"
assert B._battle_status_id(1001) == 108, B._battle_status_id(1001)
assert B._battle_status_id(1011) == 108, B._battle_status_id(1011)
assert B._battle_status_id(108) == 108
assert B._battle_status_id(109) == 109
assert B._battle_status_id(605) == 605
print("T13 OK：1001/1011(context3) → 108 战斗版；正常状态不变")

# T14：范围内无敌人时点击攻击 → 空挥包（203+225+226），不能静默 return
c, efo = battle()
c.pushes.clear()
_estr = [_json.dumps([1]), _json.dumps([]),
         _json.dumps(1340111), _json.dumps({"x": 5, "y": 5})]
assert B.on_player_attack(c, _estr), "空挥也要回包"
# 225 是 DataSegment 两包（片数 "1" + JSON）
assert count(c, 203) == 1 and count(c, 225) == 2 and count(c, 226) == 1, \
    c.pushes
print("T14 OK：范围内无目标 → 空挥 203+225+226（客户端不再卡死）")

# T15：混乱近战攻击远距离目标 → 先走到目标相邻格
import random as _rnd2
c, efo = battle()
c.state["mob_hp"] = [1000.0]
c.state.setdefault("enemy_pos", {})[str(efo)] = (0, 0)
c.state.setdefault("player_pos_by_order", {})["0"] = (10, 10)
c.state["player_pos"] = (10, 10)
B.gm_apply_status(c, 109, 3, orders=[efo])
_o_dmg = B._confused_damage
_o_choice = _rnd2.choice
_o_attr = B._hit_attr
B._confused_damage = lambda *a: 100
_rnd2.choice = lambda seq: "enemy" if "enemy" in seq else seq[0]
B._hit_attr = lambda conn, o, a: 1.0 if int(a) == 14 else 0.0
try:
    assert B._confused_act(c, efo)
    assert c.state["enemy_pos"][str(efo)] == (11, 10), \
        c.state.get("enemy_pos")
finally:
    B._confused_damage = _o_dmg
    _rnd2.choice = _o_choice
    B._hit_attr = _o_attr
print("T15 OK：混乱远距离攻击 → 先移动到目标相邻格 (11,10)")

# T16：敌方 DEF DOWN（119 / case519）→ _attr_mods 生效 + 224 实时同步 +
# gm_battle_targets 的 attrs 是"当前最终值"
c, efo = battle()
_base_def = B._live_attrs(c, efo).get("7")
c.pushes.clear()
B.gm_apply_status(c, 119, 3, extra=[2, 20], orders=[efo])
_flat, _pct = B._attr_mods(c, efo)
assert float(_pct.get(7, 0)) == -20.0, (_flat, _pct)
_new_def = B._live_attrs(c, efo).get("7")
assert _base_def and _new_def and _new_def < _base_def, (_base_def, _new_def)
assert count(c, 224) >= 1, c.pushes
_t = [x for x in B.gm_battle_targets(c)["targets"]
      if int(x["order"]) == efo][0]
assert int(_t["attrs"]["7"]) == _new_def, _t
assert any(int(s["id"]) == 119 for s in _t["statuses"]), _t
print("T16 OK：敌方 DEF DOWN -20%%（%s→%s）+ 224 同步 + 实时属性表"
      % (_base_def, _new_def))

# T17：到期状态随攻击包 Remove 的 case_params 必须补满 6 项。
# 微笑 8057 等 pstatus 条目没有 params；客户端 RemoveStatus →
# GainOrLoseAttr.HasIcon → GetCaseParam(1) 会 ArgumentOutOfRangeException
# → 整场战斗卡死（2026-10-22 实机）。
c, efo = battle()
c.state["pstatus"][str(efo)] = [
    {"id": 8057, "case": 9999, "left": 1, "fresh": False}]
B._status_tick(c, efo)
c.pushes.clear()
B.push_action(c, 0, [], 1340111, (5, 5), (5, 5), damage=0,
              advance=False, status_tick=False)
_poll = [p for p in c.pushes if p[1] and p[1][0] == [225]]
assert _poll, c.pushes
_infos = _json.loads(_poll[-1][3][0][0])
_rm = _infos[0]["extra_status"][str(efo)]
_rm = [x for x in _rm if int(x.get("status_change") or 0) == 2]
assert _rm, _infos[0]["extra_status"]
assert len(_rm[0]["status"]["case_params"]) == 6, _rm[0]
print("T17 OK：到期状态 Remove 的 case_params 补齐 6 项（不再崩客户端）")

print("ALL OK（status effects）")
