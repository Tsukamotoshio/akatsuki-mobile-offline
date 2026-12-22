"""状态（services/battle/status）：每种异常一个用例，加上概率、抗性、增减、回合。表是编的，不依赖游戏数据。"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import skill as K                      # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import status as ST                    # noqa: E402
from server.services.battle.turn import AUTO                       # noqa: E402
from server.tests import test_battle_turn as B                     # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit      # noqa: E402

STR_UP, STR_DOWN, DEF_DOWN, SPD_DOWN, MAX_HP_UP = 516, 517, 519, 525, 512


def add(case, turns=2, kind=0, value=0, sid=None, without=(), cap=0, bound=0):
    return {"id": sid or case, "case": case, "params": [turns, kind, value, 0, 0, 0], "chance": 100, "bonus": 0, "without": without, "cures": (), "blocks": [], "cap": cap, "bound": bound, "harmful": ST.harmful(case, [turns, kind, value, 0])}


def two(case=None, **more):
    """我方一个（排在队首）、敌方两个；给了 case 就先挂在我方身上。"""
    fight = battle([unit(S.PLAYER, (5, 5), uid="p")], [unit(S.ENEMY, (6, 5), uid="a"), unit(S.ENEMY, (9, 9), uid="b")])
    if case:
        ST.attach(fight["units"][0], add(case, **more))
    return fight


def hit(fight, case):
    """我方用附加 case 的战技打第一个敌人，必中。返回 (attackees_info 里那一项, 发出的消息)。"""
    act, sent = turn(fight, status_chance=100)
    foe = fight["units"][1]
    act.attack([1], B.ADDING + case, foe["pos"])
    return json.loads(next(s for c, _, s in sent if c == 225)[0])[0]["attackees_info"]["1"], sent


def ticks(sent):
    return json.loads(next(s for c, _, s in sent if c == 225)[1])


# ---- 每种异常 ----
@pytest.mark.parametrize("case", [ST.STUN, ST.PETRIFY, ST.SLEEP, ST.FREEZE])
def test_cannot_act(case):
    fight = two(case)
    act, sent = turn(fight)
    act.act(AUTO)
    assert [m[0] for m in sent if m[0] in (203, 205, 206, 207)] == [207] and fight["units"][0]["pos"] == [5, 5]
    assert ST.flags(fight["units"][0])["5"] == 1


@pytest.mark.parametrize("case, critical", [(ST.STUN, True), (ST.SLEEP, True), (ST.CHAOS, True), (ST.FREEZE, False), (ST.PETRIFY, False)])
def test_helpless_are_always_hit(case, critical):
    me, foe, plain = unit(S.PLAYER, (0, 0)), unit(S.ENEMY, (1, 0)), B.skill(B.NEAR)
    foe["raw"][13] = foe["attrs"][13] = 500
    assert ST.hit_rate(me, foe, plain, B.RULES) == 0 and ST.critical_rate(me, foe, B.RULES) == 0
    ST.attach(foe, add(case))
    assert ST.hit_rate(me, foe, plain, B.RULES) == 100 and (ST.critical_rate(me, foe, B.RULES) == 100) == critical


def test_sleep_ends_when_hit():
    fight = two()
    ST.attach(fight["units"][1], add(ST.SLEEP))
    shown, sent = hit(fight, STR_DOWN)
    assert [(c["status_change"], c["status"]["id"]) for c in shown["status"]] == [(2, ST.SLEEP), (1, STR_DOWN)]
    assert [m for m in sent if m[0] == ST.REMOVE] == [(ST.REMOVE, [ST.SLEEP], ["a"])] and not ST.has(fight["units"][1], ST.SLEEP)


@pytest.mark.parametrize("case, loss", [(ST.POISON, 70), (ST.BURN, 100), (ST.FREEZE, 130)])
def test_damage_after_the_action(case, loss):
    fight = two(case)
    act, sent = turn(fight)
    act.wait()
    info, = ticks(sent)
    assert info["attackees_info"]["0"]["diff_hp"] == -loss and info["roles_data_update"]["role_update"]["0"]["hp"] == 1000 - loss and fight["units"][0]["hp"] == 1000 - loss


def test_damage_after_the_action_never_kills():
    fight = two(ST.POISON)
    ST.attach(fight["units"][0], add(ST.BURN))
    fight["units"][0]["hp"] = 80
    act, sent = turn(fight)
    act.wait()
    assert fight["units"][0]["hp"] == 1 and [i["attackees_info"]["0"]["diff_hp"] for i in ticks(sent)] == [-70, -9]


def test_craft_ban_allows_arts_only():
    me = unit(S.PLAYER, (0, 0), cp=200)
    ST.attach(me, add(ST.NO_CRAFT))
    assert [K.usable(me, K.load(B.Design(), s)) for s in (B.NEAR, B.CRAFT, B.SCRAFT, B.ART)] == [False, False, False, True]
    assert ST.flags(me)["2"] == 1


def test_craft_ban_refuses_s_break():
    fight = two(ST.NO_CRAFT)
    fight["units"][0]["cp"] = 200
    act, sent = turn(fight)
    act.sbreak(0)
    assert sent == [(210, [0], [])]


def test_art_ban_and_broken_cast():
    fight = two()
    fight["units"][1]["spelling"] = {"skill": B.ART, "target": 0, "ally": False, "fallen": False}
    shown, _ = hit(fight, ST.NO_ART)
    assert shown["cancel_spell"] is True and fight["units"][1]["spelling"] is None and ST.flags(fight["units"][1])["1"] == 1
    assert not K.usable(fight["units"][1], K.load(B.Design(), B.ART)) and K.usable(fight["units"][1], K.load(B.Design(), B.NEAR))


def test_interrupt_only_breaks_the_cast():
    fight = two()
    fight["units"][1]["spelling"] = {"skill": B.ART, "target": 0, "ally": False, "fallen": False}
    shown, _ = hit(fight, ST.INTERRUPT)
    assert shown["cancel_spell"] is True and shown["status"] == [] and fight["units"][1]["status"] == []


def test_blind_lowers_the_hit_rate():
    me, foe, plain = unit(S.PLAYER, (0, 0)), unit(S.ENEMY, (1, 0)), B.skill(B.NEAR)
    ST.attach(me, add(ST.BLIND, 3, 25))
    assert ST.hit_rate(me, foe, plain, B.RULES) == 75
    ST.attach(me, add(ST.BLIND, 3, 0))                             # 参数没填数字的用默认值
    assert ST.hit_rate(me, foe, plain, B.RULES) == 70
    me["status"][0]["params"] = [3, 2, 25, 0, 0, 0]                # 带 ValueType 的写法
    assert ST.hit_rate(me, foe, plain, B.RULES) == 75


def test_chaos_hits_anyone_with_the_normal_attack():
    struck = set()
    for seed in range(20):
        fight = battle([unit(S.PLAYER, (5, 5), [B.CRAFT], uid="p", cp=200), unit(S.PLAYER, (6, 5), uid="q")], [unit(S.ENEMY, (4, 5), uid="a")])
        ST.attach(fight["units"][0], add(ST.CHAOS))
        act, sent = turn(fight)
        act.rng = random.Random(seed)
        act.act(AUTO)
        info = json.loads(next(s for c, _, s in sent if c == 225)[0])[0]
        assert info["skill"] == B.NEAR
        struck |= set(info["attackees_info"])
        assert all(a["diff_hp"] < 0 for a in info["attackees_info"].values())
    assert struck == {"1", "2"} and ST.flags(fight["units"][0])["9"] == 1


# ---- 能力值 ----
def test_changes_use_the_bare_value():
    me = S.unit(S.PLAYER, "u", 1, 1, {1: 0, 2: 1000, 4: 0, 6: 180, 7: 100}, (0, 0), bare={2: 500, 6: 100})
    ST.attach(me, add(STR_UP, 2, 2, 25))
    assert me["attrs"][6] == 205
    ST.attach(me, add(STR_UP, 2, 1, 7, sid=9))                     # 不同来源叠加
    assert me["attrs"][6] == 212
    ST.attach(me, add(STR_UP, 2, 2, 80, sid=10))                   # 一个来源最多 50%
    assert me["attrs"][6] == 262
    ST.remove(me)
    assert me["attrs"] == me["raw"]


def test_decreases_stack_but_stop_at_all_of_it():
    me = unit(S.PLAYER, (0, 0))
    for sid in (1, 2, 3):
        ST.attach(me, add(DEF_DOWN, 2, 2, 50, sid=sid))
    assert me["attrs"][7] == 0
    ST.attach(me, add(SPD_DOWN, 2, 1, 999))
    assert me["attrs"][10] == 1                                    # SPD 最少 1


def test_rates_change_by_points():
    me = unit(S.PLAYER, (0, 0))
    ST.attach(me, add(536, 2, 2, 50))
    ST.attach(me, add(538, 2, 1, 20))
    assert (me["attrs"][17], me["attrs"][19]) == (50, 20)


def test_health_is_cut_when_the_limit_drops_back():
    fight = two(MAX_HP_UP, turns=1, kind=2, value=20)
    me = fight["units"][0]
    assert me["attrs"][2] == 1200
    me["hp"] = 1150
    act, sent = turn(fight)
    act.wait()
    assert me["hp"] == 1000 and [m[1] for m in sent if m[0] == 224] == [[0, 2, 1000], [0, 1, 1000]]


def test_rate_missing_from_the_table_is_put_back():
    fight = two(536, turns=1, kind=1, value=50)
    act, sent = turn(fight)
    act.wait()
    assert [m[1] for m in sent if m[0] == 224] == [[0, 17, 0]]


def test_speed_change_reaches_the_client_before_the_delay_is_counted():
    fight = two()
    _, sent = hit(fight, SPD_DOWN)
    at = {c: i for i, (c, *_) in enumerate(sent)}
    assert at[225] < at[ST.APPEND] < at[224] < at[226] and [m[1] for m in sent if m[0] == 224] == [[1, 10, 37]]


# ---- 回合、互斥 ----
def test_turns_are_counted_on_the_bearers_own_actions():
    fight = two(STR_UP, turns=2, kind=2, value=25)
    me = fight["units"][0]
    act, sent = turn(fight)
    act.wait()
    assert me["status"][0]["tick"] == 1 and (ST.TICK, [STR_UP], ["p"]) in sent
    assert ticks(sent)[0]["extra_status"]["0"][0]["status_change"] == ST.UPDATED
    fight["line"].sort(key=lambda x: x[0])
    fight["ready"] = True
    act, sent = turn(fight)
    act.wait()
    assert me["status"] == [] and (ST.REMOVE, [STR_UP], ["p"]) in sent and me["attrs"][6] == 100


def test_status_from_this_action_is_not_counted_yet():
    fight = two()
    act, sent = turn(fight)
    act.attack([0], B.ADDING + STR_UP, (5, 5))
    assert fight["units"][0]["status"][0]["tick"] == 0 and ticks(sent) == []


def test_unlimited_status_stays():
    me = unit(S.PLAYER, (0, 0))
    ST.attach(me, add(STR_UP, 0, 2, 25))
    assert ST.tick(me) == [] and me["status"][0]["tick"] == 0


def test_exclusive_group_removes_the_other():
    me = unit(S.PLAYER, (0, 0))
    ST.attach(me, add(ST.PETRIFY, sid=110))
    ST.attach(me, add(STR_UP, sid=7))
    rows = [{"_statusId": 103, "_statusCase": 0}, {"_statusId": 110, "_statusCase": 0}, {"_statusId": 0, "_statusCase": 0}]
    changes = ST.attach(me, add(ST.FREEZE, sid=103, without=rows))
    assert [(what, s["id"]) for what, s in changes] == [(ST.REMOVED, 110), (ST.ADDED, 103)] and [s["id"] for s in me["status"]] == [7, 103]


def test_cures_remove_what_they_name():
    skill = {"_type": K.CRAFT, "_add1": 10101, "_add2": 10111, "_add3": 10112}
    one, ailments, decreases = ST.adds(Design(), skill)
    left = []
    for cure in (one, ailments, decreases):
        me = unit(S.PLAYER, (0, 0))
        for case in (ST.POISON, ST.STUN, STR_DOWN, STR_UP):
            ST.attach(me, add(case))
        ST.attach(me, cure)
        left.append([s["case"] for s in me["status"]])
    assert left == [[ST.STUN, STR_DOWN, STR_UP], [STR_DOWN, STR_UP], [ST.POISON, ST.STUN, STR_UP]]


def test_the_fallen_keep_nothing():
    fight = two()
    foe = fight["units"][1]
    ST.attach(foe, add(STR_DOWN, 2, 2, 25))
    foe["hp"] = 1
    shown, sent = hit(fight, ST.STUN)
    assert shown["status"] == [] and foe["status"] == [] and (ST.REMOVE, [STR_DOWN], ["a"]) in sent


# ---- 附加：表、概率、抗性 ----
class Design:
    TEXT = {1: "攻撃クラフト：単体", 2: "攻撃クラフト：単体・STR/ATS-25%/3ターン、50%の確率で「封技・改」/2ターン"}
    STATUS = {101: (ST.POISON, 0), 107: (ST.STUN, 116), 5: (STR_DOWN, 0), 6: (1, 0), 200000: (1, 0), 10101: (1, 0), 10111: (1, 0), 10112: (1, 0)}
    GROUPS = [(116, 0, 101, 0, 0), (116, 77, 0, 0, 0), (77, 0, 0, STR_DOWN, 0), (9, 0, 101, 0, 10), (9, 0, 200000, 0, 0)]

    def row(self, table, rid):
        if table == "text_jp":
            return {"_text": self.TEXT[rid]} if rid in self.TEXT else None
        case, group = self.STATUS.get(rid, (None, 0))
        return {"_id": rid, "_case": case, "_caseParams": [3, 0, 0], "_excludingGroupId": group, "_event": 0, "_eventCounterCap": 0} if case else None

    def table(self, name):
        keys = ("_group", "_groupSubset", "_statusId", "_statusCase")
        return {i: {**dict(zip(keys, g)), "_groupParams": [g[4], 0, 0]} for i, g in enumerate(self.GROUPS)}


def test_adds_come_from_the_table():
    skill = {"_type": K.CRAFT, "_note1": 2, "_note2": 0, "_note3": 0, "_add1": 107, "_add1_replace": True, "_add1_param": [1, 0, 0], "_add2": 5, "_add2_replace": False, "_add2_param": [9, 9, 9], "_add3": 6,
             "_add4": 101, "_add4_replace": True, "_add4_param": [-1, 0, 0]}
    skill.update({"_add%d" % n: 0 for n in range(5, 13)})
    first, second = ST.adds(Design(), skill)
    assert (first["id"], first["params"], second["params"], second["chance"]) == (107, [1, 0, 0], [3, 0, 0], 100)
    assert [(r["_statusId"], r["_statusCase"]) for r in first["without"]] == [(101, 0), (0, STR_DOWN)]


@pytest.mark.parametrize("text, case, expected", [
    ("攻撃クラフト：単体・一定の確率で「状態異常：封技」/アーツ駆動解除/MOV減少", ST.NO_CRAFT, "status_chance"),
    ("攻撃クラフト：単体・一定の確率で「状態異常：封技」/アーツ駆動解除/MOV減少", 527, "status_chance"),
    ("攻撃クラフト：単体・DEF減少、確率で「状態異常：気絶」", DEF_DOWN, 100),
    ("攻撃クラフト：単体・DEF減少、確率で「状態異常：気絶」", ST.STUN, "status_chance"),
    ("攻撃クラフト：中円・確率20%で毒", ST.POISON, 20),
    ("攻撃クラフト：中円・CP-20・50%の確率で「状態異常：睡眠」", ST.SLEEP, 50),
    ("攻撃クラフト：単体\n1.DEF-25%\n2.「状態異常：封技」を40%の確率で付与", ST.NO_CRAFT, 40),
    ("攻撃クラフト：単体\n1.DEF-25%\n2.「状態異常：封技」を40%の確率で付与", DEF_DOWN, 100),
    ("攻撃クラフト：中円・高確率で「状態異常：炎傷」", ST.BURN, "status_chance_high"),
    ("攻撃クラフト：単体・火属性攻撃・「状態異常：炎傷/気絶」", ST.STUN, 100),
    ("攻撃クラフト：単体・一定の確率で「状態異常：挑発」、STR減少", STR_DOWN, 100), ("攻撃クラフト：単体・40%確率でSTR減少", STR_DOWN, 40),
    ("", ST.STUN, "status_chance"), ("", DEF_DOWN, 100)])
def test_chance_from_the_text(text, case, expected):
    assert ST.chance([text, "", ""], case) == ST.chance(["攻撃クラフト：単体", text, ""], case) == expected


@pytest.mark.parametrize("text, case, expected", [
    ("威力+10%", ST.STUN, (None, 0)), ("威力+10%、追加効果の発生確率+5%", ST.STUN, (None, 5)),
    ("暗闇の確率+5%、駆動解除の確率+15%", ST.INTERRUPT, (None, 15)), ("発動確率：封技/時崩し+25%", ST.NO_CRAFT, (None, 25)),
    ("「挑発」の発生確率+10%", STR_DOWN, (None, 0)), ("40%確率で「状態異常：封技」", ST.NO_CRAFT, (40, 0)), ("「状態異常：気絶」の発生確率は75%", ST.STUN, (75, 0))])
def test_chance_by_level(text, case, expected):
    assert ST.by_level(text, case) == expected


def test_numbers_that_already_differ_by_level_get_no_bonus():
    class Levels(Design):
        TEXT = {1: "単体・25%の確率で「封技」", 2: "単体・50%の確率で「封技」", 3: "追加効果の発生確率+25%", 4: "単体・確率で「封技」"}
        rows = {1: {"_type": K.CRAFT, "_note1": 1, "_note2": 0, "_note3": 0, "_skillGroup": 7}, 2: {"_type": K.CRAFT, "_note1": 2, "_note2": 0, "_note3": 3, "_skillGroup": 7},
                3: {"_type": K.CRAFT, "_note1": 1, "_note2": 0, "_note3": 3, "_skillGroup": 8}, 4: {"_type": K.CRAFT, "_note1": 4, "_note2": 0, "_note3": 3, "_skillGroup": 9}}

        def table(self, name):
            return self.rows
    d = Levels()
    assert [ST._odds(d, d.rows[i], ST.NO_CRAFT) for i in (2, 3, 4)] == [(50, 0), (25, 25), ("status_chance", 25)]


def test_resistance():
    resist = ST.resistance(Design(), {"_statusResistOnView": 9})
    assert resist[ST.POISON] == 10 and resist[STR_DOWN] == resist[DEF_DOWN] == 0 and STR_UP not in resist
    foe = S.unit(S.ENEMY, "u", 1, 1, {2: 1, 4: 0}, (0, 0), resist=resist)
    poison = {**add(ST.POISON), "chance": 50, "bonus": 10}         # (50 + 10) × 10% = 6%
    assert ST.lands(poison, foe, B.RULES, 5.9) and not ST.lands(poison, foe, B.RULES, 6.1)
    assert not ST.lands({**add(STR_DOWN)}, foe, B.RULES, 0) and ST.lands({**add(ST.STUN), "chance": "status_chance"}, foe, B.RULES, 29)
