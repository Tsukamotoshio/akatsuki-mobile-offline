"""持续效果（services/battle/modifier，以及 status、turn 里用到它的地方）：每条规则一个用例。表是编的，不依赖游戏数据。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import ai                             # noqa: E402
from server.services.battle import damage as D                    # noqa: E402
from server.services.battle import effect as E                    # noqa: E402
from server.services.battle import modifier as M                  # noqa: E402
from server.services.battle import skill as K                     # noqa: E402
from server.services.battle import state as S                     # noqa: E402
from server.services.battle import status as ST                   # noqa: E402
from server.services.battle.turn import AUTO, MANUAL              # noqa: E402
from server.tests import test_battle_turn as B                    # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit     # noqa: E402

GUARD, REFLECT, GUARD_PHYSICAL, REFLECT_MAGIC = 768, 769, 770, 773
PLAIN = B.skill(B.NEAR)                                           # 100 力量打 40 防御：250 − 50 = 200


def add(case, *params, sid=None, **more):
    params = [*params, 0, 0, 0, 0, 0, 0][:6]
    return {"id": sid or case, "case": case, "params": params, "chance": 100, "bonus": 0, "without": [], "cures": (), "blocks": [], "cap": 0, "bound": 0, "harmful": ST.harmful(case, params), **more}


def pair(*mine, foe=(), **me):
    """我方一个排在队首（mine 是身上的状态）、敌方两个（foe 是第一个身上的）。"""
    fight = battle([unit(S.PLAYER, (5, 5), uid="p", **me)], [unit(S.ENEMY, (6, 5), uid="a"), unit(S.ENEMY, (9, 9), uid="b")])
    for order, adds in ((0, mine), (1, foe)):
        for a in adds:
            ST.attach(fight["units"][order], a, src=None)
    return fight


def strike(fight, targets=(1,), adds=(), side=K.FOE, **row):
    """队首的打 targets。返回 (演出, 行动结束的演出, 发出的消息)。"""
    act, sent = turn(fight)
    skill = {**K.load(B.Design(), B.NEAR), "adds": list(adds), "cast": side, **row}
    me = fight["units"][0]
    act._strike(me, [fight["units"][o] for o in targets], skill, me["pos"], fight["units"][targets[0]]["pos"])
    text = next(s for c, _, s in sent if c == 225)
    return json.loads(text[0])[0], json.loads(text[1]), sent


# ---- 打多少 ----
@pytest.mark.parametrize("status, expected", [
    (add(702, 0, 2, 50), 300), (add(703, 0, 1, 25), 150), (add(704, 0, 1, 30), 230),
    (add(M.BY_TYPE, 0, 0, 0, 50, 50), 300), (add(M.BY_TYPE, 0, 1, 1, 50, 50), 300), (add(M.BY_TYPE, 0, 2, 0, 50, 50), 200), (add(M.BY_TYPE, 0, 0, 6, 50, 50), 200),
    (add(M.BY_TYPE, 0, 0, 0, -50, -50), 100), (add(M.BY_TYPE, 0, 0, 0, -800, -800), 1),
    (add(710, 0, 3, 50), 300), (add(710, 0, 4, 50), 200), (add(711, 0, 3, 50), 100),
    (add(M.BY_LOST_HP, 0, 10, 0, 10), 300), (add(M.BY_LOST_HP, 0, 10, 2, 10), 200)])
def test_damage_dealt(status, expected):
    me, foe = unit(S.PLAYER, (0, 0), hp=500), unit(S.ENEMY, (1, 0), element=3)
    ST.attach(me, status)
    assert M.damage(me, foe, PLAIN, B.RULES) == expected


@pytest.mark.parametrize("status, expected", [(add(706, 0, 2, 25), 150), (add(707, 0, 1, 50), 300), (add(709, 0, 1, 30), 230), (add(712, 0, 5, 20), 240), (add(712, 0, 6, 20), 200), (add(713, 0, 5, 20), 160)])
def test_damage_taken(status, expected):
    me, foe = unit(S.PLAYER, (0, 0), element=5), unit(S.ENEMY, (1, 0))
    ST.attach(foe, status)
    assert M.damage(me, foe, PLAIN, B.RULES) == expected


def test_damage_grows_with_the_raised_limit():
    me, foe = unit(S.PLAYER, (0, 0)), unit(S.ENEMY, (1, 0))
    ST.attach(me, add(M.BY_MAX_HP, 0, 10, 0, 5))
    assert M.damage(me, foe, PLAIN, B.RULES) == 200
    ST.attach(me, add(512, 0, 2, 40))
    assert M.damage(me, foe, PLAIN, B.RULES) == 240


def test_critical_and_overcoming():
    me, foe = unit(S.PLAYER, (0, 0), element=1), unit(S.ENEMY, (1, 0), element=2)
    ST.attach(me, add(M.CRITICAL, 0, 50))
    ST.attach(me, add(M.OVERCOMING, 0, 50))
    assert M.damage(me, foe, PLAIN, B.RULES) == int(200 * 1.34 * 1.5) and M.damage(me, foe, PLAIN, B.RULES, critical=True) == int(200 * 1.34 * 1.5 * 2)
    ST.attach(me, add(M.CRITICAL, 0, -500))
    assert M.damage(me, foe, PLAIN, B.RULES, critical=True) == M.damage(me, foe, PLAIN, B.RULES)      # 暴击不会比不暴击还低


def test_element_rate_of_the_target():
    me, foe, fire = unit(S.PLAYER, (0, 0)), unit(S.ENEMY, (1, 0)), {**PLAIN, "_element": 3}
    ST.attach(foe, add(546, 0, 1, 50))
    ST.attach(foe, add(556, 0, 1, 25))
    assert M.damage(me, foe, fire, B.RULES) == 350 and M.damage(me, foe, PLAIN, B.RULES) == 200


@pytest.mark.parametrize("case, params, bad", [
    (546, (2, 1, 50), True), (547, (2, 1, 50), False), (697, (2, 1, 50), False), (706, (2, 1, 50), False), (707, (2, 1, 50), True), (703, (2, 1, 50), True), (712, (2, 5, 20), True),
    (M.BY_TYPE, (2, 0, 0, 30), False), (M.BY_TYPE, (2, 0, 0, -30), True), (M.CRITICAL, (2, -50), True), (1064, (2, 0, 50), True), (1075, (2, 50), False), (GUARD, (0,), False), (M.TAUNT, (2,), True)])
def test_which_ones_are_harmful(case, params, bad):
    assert ST.harmful(case, [*params, 0, 0, 0]) is bad


# ---- 消耗、延迟 ----
def test_costs_follow_the_status():
    me = unit(S.PLAYER, (0, 0), cp=100, ep=100)
    craft, art, fire, scraft = B.skill(B.CRAFT), B.skill(B.ART), {**B.skill(B.ART), "_element": 3}, B.skill(B.SCRAFT)
    ST.attach(me, add(685, 0, 2, 50))
    assert [K.cost(me, s)[1] for s in (craft, art, fire, scraft)] == [20, 20, 10, 100]
    ST.attach(me, add(694, 0, 1, 50))
    ST.attach(me, add(697, 0, 1, 10))
    assert [K.cost(me, s)[1] for s in (craft, scraft)] == [20, 100]                     # 20 × 150% − 10；S クラフト不变
    ST.attach(me, add(697, 0, 1, 99))
    assert K.cost(me, craft) == ("cp", 0) and me["attrs"][49] == -99


def test_delay_rates():
    me = unit(S.PLAYER, (0, 0))
    for a in (add(1065, 0, 2, 50), add(1062, 0, 0, 0, 30), add(1072, 0, 3, 100), add(1075, 0, 20)):
        ST.attach(me, a)
    rates = M.rates(me)
    assert rates[M.TARRY] == 80 and rates[M.TARRY + 3] == 50 and rates[M.TARRY + 20] == 130 and M.TARRY + 11 not in rates
    assert rates[M.CAST + 3] == 180 and rates[M.CAST] == 80


def test_delay_rate_reaches_the_client_before_it_counts():
    fight = pair(add(1065, 2, 1, 50), foe=[add(1074, 2, 100)])
    act, sent = turn(fight)
    fight["ready"] = False
    act.start()
    assert [m[0] for m in sent] == [219] * 8 + [220] * 8 + [211] and (219, [0, 20, 50], []) in sent and (220, [1, 0, 200], []) in sent
    _, _, sent = strike(fight)
    assert dict(map(tuple, fight["line"]))[0] - dict(map(tuple, fight["line"]))[1] == 30 * 50 // 100 * 2      # SPD 50


def test_delay_rate_of_others_goes_out_with_the_action():
    """别人的赶在 226 之前；自己的不行，客户端会拿新的率算这一手。"""
    fight = pair(add(1064, 1, 0, 50))
    act, sent = turn(fight)
    fight["ready"] = False
    act.start()
    _, _, sent = strike(fight, adds=[add(1074, 2, 100)])
    kinds = [m[0] for m in sent]
    assert (220, [1, 0, 200], []) in sent and 219 not in kinds and kinds.index(220) < kinds.index(226)
    assert dict(fight["line"])[0] == 90 and fight["units"][0]["status"] == []            # 剩一回合的率，这一手还算
    act, sent = turn(fight)
    fight["ready"] = False
    act.start()
    assert (219, [0, 0, 100], []) in sent and 220 not in [m[0] for m in sent]


def test_price_is_set_when_the_cast_begins():
    fight = pair(add(685, 1, 2, 100), ep=5)
    me = fight["units"][0]
    act, _ = turn(fight)
    act._cast(me, {**K.load(B.Design(), B.ART), "_element": 3}, (6, 5), 1)
    assert me["status"] == [] and K.cost(me, K.load(B.Design(), B.ART)) == ("ep", 20)
    fight["line"].sort(key=lambda x: x[0])
    act, _ = turn(fight)
    act.attack([1], B.ART, (6, 5))
    assert me["ep"] == 5 and fight["units"][1]["hp"] < 1000


# ---- 护盾、反射 ----
def test_shield_stops_everything_and_is_used_up():
    fight = pair(foe=[add(GUARD, 0, cap=2)])
    foe = fight["units"][1]
    info, after, sent = strike(fight, adds=[add(517, 2, 2, 25), add(E.FIXED, 6, 100), add(516, 2, 2, 25)])
    shown = info["attackees_info"]["1"]
    assert shown["is_guard"] and "diff_hp" not in shown and foe["hp"] == 1000 and fight["units"][0]["cp"] == 0
    assert [(c["status_change"], c["status"]["event_counter"]) for c in shown["status"]] == [(3, 1)] and (ST.USE, [GUARD], ["a"]) in sent
    assert [s["case"] for s in foe["status"]] == [GUARD] and fight["units"][0]["status"] == []
    fight["ready"] = True
    fight["line"].sort(key=lambda x: x[0])
    _, _, sent = strike(fight)
    assert foe["status"] == [] and (ST.REMOVE, [GUARD], ["a"]) in sent and foe["hp"] == 1000


def test_physical_shield_lets_magic_through():
    fight = pair(foe=[add(GUARD_PHYSICAL, 0, cap=1)])
    strike(fight, _atkType=1)
    assert fight["units"][1]["hp"] < 1000 and fight["units"][1]["status"]


def test_a_miss_leaves_the_shield():
    fight = pair(foe=[add(GUARD, 0, cap=1)])
    fight["units"][1]["attrs"][13] = 999
    strike(fight)
    assert fight["units"][1]["status"]


@pytest.mark.parametrize("mine, adds", [([add(M.PIERCE, 0, 1, 100)], []), ([], [add(M.PIERCE, -2, 0, 100)]), ([], [add(M.PIERCE, 0, 5, 100)])])
def test_piercing_a_shield(mine, adds):
    fight = pair(*mine, foe=[add(GUARD, 0, cap=1)])
    info, _, _ = strike(fight, adds=adds)
    assert fight["units"][1]["hp"] == 800 and "is_guard" not in info["attackees_info"]["1"]
    assert fight["units"][1]["status"] == [] and len(fight["units"][0]["status"]) == len(mine)                    # 招式自带的只管这一招


def test_piercing_only_for_its_kind_of_skill():
    fight = pair(add(M.PIERCE, 0, 6, 100), foe=[add(GUARD, 0, cap=1)])
    strike(fight)
    assert fight["units"][1]["hp"] == 1000


def test_reflection_hurts_the_attacker():
    fight = pair(foe=[add(REFLECT, 0, cap=1)])
    info, after, _ = strike(fight)
    assert info["attackees_info"]["1"]["is_guard"] and fight["units"][1]["hp"] == 1000
    assert fight["units"][0]["hp"] == 800 and after[0]["attackees_info"]["0"]["diff_hp"] == -200


def test_reflection_bounces():
    fight = pair(add(REFLECT_MAGIC, 0, cap=1), foe=[add(REFLECT, 0, cap=1)])
    info, after, _ = strike(fight)
    assert fight["units"][0]["hp"] == 1000 and after[0]["attackees_info"]["0"]["is_guard"] and not any(u["status"] for u in fight["units"].values())
    assert fight["units"][1]["hp"] == 800 and info["attackees_info"]["1"]["diff_hp"] == -200 and not info["attackees_info"]["1"]["is_guard"]


def test_endless_reflection_stops():
    fight = pair(add(REFLECT, 0), foe=[add(REFLECT, 0)])
    strike(fight)
    assert [u["hp"] for u in fight["units"].values()] == [1000] * 3


def test_attacker_felled_by_the_reflection_gains_nothing():
    fight = pair(add(M.DAMAGE_TO_HP, 0, 2, 100), foe=[add(REFLECT, 0, cap=1)], hp=50)
    fight["units"][2]["pos"] = [7, 7]
    _, after, sent = strike(fight, (1, 2), adds=[add(516, 2, 2, 25), add(E.GAIN_CP, 1, 50)])
    me = fight["units"][0]
    assert (me["hp"], me["cp"], me["status"]) == (0, 0, []) and fight["units"][2]["hp"] == 800
    assert [m[0] for m in sent][-2:] == [202, 226] and after[0]["roles_data_update"]["role_update"]["0"]["hp"] == 0


def test_field_goes_with_its_shield():
    """「領域」：几条不限回合的跟着有次数的护盾。"""
    field = [add(GUARD, 0, sid=20, cap=1), add(702, 0, 2, 100, bound=20), add(697, 0, 1, 99, bound=20), add(516, 0, 2, 25)]
    fight = pair(foe=field)
    foe = fight["units"][1]
    assert foe["attrs"][24] == 200
    info, _, _ = strike(fight)
    assert [s["case"] for s in foe["status"]] == [516] and 24 not in foe["attrs"] and [c["status_change"] for c in info["attackees_info"]["1"]["status"]] == [2, 2, 2]
    ST.attach(foe, field[1])                                       # 护盾没中，跟着的也不给
    assert [s["case"] for s in foe["status"]] == [516]


# ---- 戦闘不能回避、伤害转 HP、回复量 ----
def test_near_death_is_survived_once():
    fight = pair(foe=[add(M.UNDYING, 0, cap=1)])
    foe = fight["units"][1]
    foe["hp"] = 100
    assert ST.flags(foe)["6"] == 1
    info, _, _ = strike(fight)
    assert foe["hp"] == 1 and foe["status"] == [] and info["attackees_info"]["1"]["diff_hp"] == -200
    fight["line"].sort(key=lambda x: x[0])
    strike(fight)
    assert foe["hp"] == 0


@pytest.mark.parametrize("adds", [[add(E.DEATH)], [add(E.LOSE_HP, 2, 100)]])
def test_instant_death_is_survived_too(adds):
    fight = pair(foe=[add(M.UNDYING, 2)])
    info, _, _ = strike(fight, adds=adds, _power=0)
    assert fight["units"][1]["hp"] == 1 and len(fight["units"][1]["status"]) == 1 and info["attackees_info"]["1"]["diff_hp"] == -1000


def test_near_death_covers_the_whole_action():
    fight = pair(foe=[add(M.UNDYING, 0, cap=1)])
    fight["units"][1]["hp"] = 100
    strike(fight, adds=[add(E.DEATH)])
    assert fight["units"][1]["hp"] == 1 and fight["units"][1]["status"] == []


@pytest.mark.parametrize("beaten, magic, left", [(False, 0, 0), (False, 1, 1), (True, 1, 0), (True, 0, 1)])
def test_near_death_can_be_beaten_by_one_kind_of_attack(beaten, magic, left):
    fight = pair(foe=[add(M.UNDYING, 3, beaten=beaten)])
    fight["units"][1]["hp"] = 100
    strike(fight, _atkType=magic)
    assert fight["units"][1]["hp"] == left


@pytest.mark.parametrize("attr, left", [(D.STR, 0), (D.ATS, 1)])
def test_extra_blows_count_as_attacks_too(attr, left):
    fight = pair(foe=[add(M.UNDYING, 3, beaten=False)])
    act, _ = turn(fight)
    act._extra(fight["units"][0], fight["units"][1], add(E.EXTRA, attr, 100000, 1), {"is_hit": True, "status": []})
    assert fight["units"][1]["hp"] == left


def test_damage_turns_into_health():
    fight = pair(add(M.DAMAGE_TO_HP, 0, 2, 50), foe=[add(M.HURT_TO_HP, 0, 2, 25)], hp=500)
    info, after, _ = strike(fight)
    assert fight["units"][1]["hp"] == 850 and info["attackees_info"]["1"]["diff_hp"] == -150
    assert fight["units"][0]["hp"] == 600 and after[0]["attackees_info"]["0"]["diff_hp"] == 100


def test_healing_rates():
    healer, ally = unit(S.PLAYER, (0, 0)), unit(S.PLAYER, (1, 0), hp=100)
    assert M.heal(healer, ally, PLAIN, B.RULES) == 100
    ST.attach(healer, add(1066, 0, 50))
    ST.attach(ally, add(715, 0, 2, 20))
    ST.attach(ally, add(714, 0, 1, 5))
    assert M.heal(healer, ally, PLAIN, B.RULES) == 125
    ST.attach(ally, add(715, 0, 2, 500))
    assert M.heal(healer, ally, PLAIN, B.RULES) == 5 and E.resource(ally, add(E.GAIN_HP, 2, 50))["hp"] == 5


# ---- 隐身、挑発 ----
def test_stealth_strikes_critically_and_ends():
    fight = pair(add(M.INVISIBLE, 3, cap=1), foe=[])
    info, _, sent = strike(fight)
    assert info["attackees_info"]["1"]["is_critical"] and fight["units"][0]["status"] == [] and (ST.REMOVE, [M.INVISIBLE], ["p"]) in sent
    assert info["extra_status"]["0"][0]["status_change"] == 2


def test_stealth_survives_a_miss_and_hides_from_foes():
    fight = pair(add(M.INVISIBLE, 3, cap=1))
    me, foe = fight["units"][0], fight["units"][1]
    foe["attrs"][13] = 999
    strike(fight)
    assert ST.has(me, M.INVISIBLE) and ST.flags(me)["11"] == 1
    fight["line"].sort(key=lambda x: x[0] != 1)
    act, sent = turn(fight)
    act.act()
    assert sent[0][0] == 207 and me["hp"] == 1000                  # 谁都看不见，待机


def test_taunted_goes_for_the_taunter():
    fight = pair()
    me = fight["units"][0]
    ST.attach(me, add(M.TAUNT, 2), src=2)
    assert ST.flags(me)["12"] == 1 and [u["order"] for u in ai.prey(me, S.on_field(fight))] == [2]
    act, sent = turn(fight)
    act.act(MANUAL)
    assert sent[0][0] == 206 and S.distance(me, fight["units"][2]) < 5       # 眼前的不打，去找挑発它的
    fight["units"][2]["hp"] = 0
    assert [u["order"] for u in ai.prey(me, S.on_field(fight))] == [1]


def test_fight_ends_with_the_pillar_standing():
    fight = pair()
    fight["units"][2]["passives"] = [S.PILLAR]
    fight["units"][1]["hp"] = 1
    _, _, sent = strike(fight)
    assert [m[0] for m in sent][-2:] == [202, 226] and fight["units"][2]["hp"] > 0
    assert next(m for m in sent if m[0] == 202)[2][0] == "true"


def test_pillar_is_hit_last():
    fight = pair()
    me, near, far = (fight["units"][i] for i in range(3))
    near["passives"] = [S.PILLAR]
    assert [u["order"] for u in ai.prey(me, S.on_field(fight))] == [2]
    ST.attach(me, add(M.TAUNT, 2), src=1)
    assert [u["order"] for u in ai.prey(me, S.on_field(fight))] == [1]       # 被它挑発了还是得打它
    me["status"].clear()
    far["hp"] = 0
    assert [u["order"] for u in ai.prey(me, S.on_field(fight))] == [1]


def test_taunter_is_remembered():
    fight = pair()
    strike(fight, adds=[add(M.TAUNT, 2)])
    assert fight["units"][1]["status"][0]["src"] == 0


def test_taunted_cannot_break_in():
    fight = pair(add(M.TAUNT, 2), cp=200)
    act, sent = turn(fight)
    act.sbreak(0)
    assert sent == [(210, [0], [])]


# ---- 解除、表 ----
def test_dispel_takes_the_named_ones_from_the_target():
    fight = pair(add(516, 0, 2, 25), foe=[add(516, 0, 2, 25), add(518, 0, 2, 25)])
    rows = [{"_statusId": 516, "_statusCase": 0}]
    info, _, _ = strike(fight, adds=[add(ST.BASIC, 0, sid=9, without=rows, harmful=True)])
    assert [s["case"] for s in fight["units"][1]["status"]] == [518] and len(fight["units"][0]["status"]) == 1
    assert [(c["status_change"], c["status"]["id"]) for c in info["attackees_info"]["1"]["status"]] == [(2, 516)]


class Table:
    """状态 1：解除 2（增益）；5：解除 6（减益）；3 护盾 2 次；4 跟着护盾的；7 不认识；8 只有触发事件的。"""
    STATUS = {1: (ST.BASIC, 10, 0, 0), 2: (516, 0, 0, 0), 3: (GUARD, 0, 23, 2), 4: (702, 0, 0, 0), 5: (ST.BASIC, 11, 0, 0), 6: (517, 0, 0, 0), 7: (9999, 0, 0, 0), 8: (ST.BASIC, 10, 2, 0)}

    def row(self, table, rid):
        if table != "status" or rid not in self.STATUS:
            return None
        case, group, event, cap = self.STATUS[rid]
        return {"_id": rid, "_case": case, "_caseParams": [0, 2, 10, 0, 0, 0], "_excludingGroupId": group, "_event": event, "_eventCounterCap": cap}

    def table(self, name):
        return {1: {"_group": 10, "_groupSubset": 0, "_statusId": 2, "_statusCase": 0}, 2: {"_group": 11, "_groupSubset": 0, "_statusId": 6, "_statusCase": 0}} if name == "status_group" else {}


@pytest.mark.parametrize("text, beaten, bound", [
    ("・「我流の領域」が切れると、効果2の戦闘不能回避（赤）を解除する。\n2.戦闘不能回避（赤）\n※物理攻撃によりこの効果は貫通が可能です。", False, 3),
    ("※魔法攻撃によりこの効果は貫通が可能です。", True, 0), ("戦闘開始時、戦闘不能回避1回を獲得する。", None, 0)])
def test_near_death_limits_come_from_the_note(text, beaten, bound):
    class Noted(Table):
        STATUS = {3: (GUARD_PHYSICAL, 0, 23, 1), 4: (M.UNDYING, 0, 19, 0)}

        def row(self, table, rid):
            return {"_text": text} if table == "text_jp" else super().row(table, rid)

    skill = {"_id": 1, "_type": ST.PASSIVE, "_note1": 5, "_add1": 3, "_add2": 4, "_add1_replace": False, "_add2_replace": False}
    undying = ST.adds(Noted(), skill)[1]
    assert (undying.get("beaten"), undying["bound"]) == (beaten, bound)
    foe = unit(S.ENEMY, (1, 0))
    for a in ST.adds(Noted(), skill):
        ST.attach(foe, a, src=None)
    ST.use(foe, foe["status"][0])                                  # 领域用掉了
    assert len(foe["status"]) == (0 if bound else 1)


def test_adds_from_the_table():
    skill = {"_id": 1, "_type": K.CRAFT, **{"_add%d" % n: n if n < 9 else 0 for n in range(1, 13)}, **{"_add%d_replace" % n: False for n in range(1, 13)}}
    adds = {a["id"]: a for a in ST.adds(Table(), skill)}
    assert list(adds) == [3, 1, 2, 4, 5, 6]                        # 护盾排最前；不认识的、触发类的不列也不报错
    assert (adds[3]["cap"], adds[4]["bound"], adds[2]["bound"], adds[1]["bound"]) == (2, 3, 3, 0)
    assert adds[1]["harmful"] and not adds[5]["harmful"]
