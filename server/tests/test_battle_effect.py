"""当场结算的附加效果（services/battle/effect、turn、ground.push）：每种一个用例。表是编的，不依赖游戏数据。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import ai                             # noqa: E402
from server.services.battle import effect as E                    # noqa: E402
from server.services.battle import ground as G                    # noqa: E402
from server.services.battle import skill as K                     # noqa: E402
from server.services.battle import state as S                     # noqa: E402
from server.services.battle import status as ST                   # noqa: E402
from server.tests import test_battle_turn as B                    # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit     # noqa: E402


def add(case, *params, chance=100):
    return {"id": case, "case": case, "params": [*params, 0, 0, 0, 0, 0, 0][:6], "chance": chance, "bonus": 0, "without": [], "cures": (), "blocks": [], "cap": 0, "bound": 0, "harmful": ST.harmful(case, [*params, 0, 0, 0, 0])}


def use(fight, targets, *adds, power=0, target=B.FOES, at=None, shift=0, knock=(None, 0), **rules):
    """队首的我方对 targets 用一招。返回 (演出, 行动结束的演出, 发出的消息)。"""
    act, sent = turn(fight, **rules)
    skill = {**K.load(B.Design(), B.ADDING + 512), "_id": 1, "_power": power, "adds": list(adds), "shift": shift, "knock": knock,
             "cast": K.FOE if target == B.FOES else K.SELF | K.TEAM | K.TEAM_FALLEN}
    units = fight["units"]
    act._strike(units[0], [units[o] for o in targets], skill, units[0]["pos"], at or units[targets[0]]["pos"])
    text = next(s for c, _, s in sent if c == 225)
    return json.loads(text[0])[0], json.loads(text[1]), sent


def two(**me):
    return battle([unit(S.PLAYER, (5, 5), uid="p", **me), unit(S.PLAYER, (5, 6), uid="q")], [unit(S.ENEMY, (6, 5), uid="a", ep=50, cp=60), unit(S.ENEMY, (9, 9), uid="b")])


# ---- 增减 ----
def test_loss_on_a_foe():
    fight = two()
    info, _, _ = use(fight, [2], add(E.LOSE_HP, 2, 30), add(E.LOSE_EP, 1, 80), add(E.LOSE_CP, 1, 20))
    foe = fight["units"][2]
    assert (foe["hp"], foe["ep"], foe["cp"]) == (700, 0, 40)
    shown = info["attackees_info"]["2"]
    assert (shown["diff_hp"], shown["diff_ep"], shown["diff_cp"]) == (-300, -50, -20) and shown["show_ep_diff"] and shown["show_cp_diff"]
    assert info["roles_data_update"]["role_update"]["2"] == {"hp": 700, "ep": 0, "cp": 40}


def test_gain_and_price_on_an_ally():
    fight = two(hp=200)
    info, _, _ = use(fight, [0], add(E.LOSE_HP, 2, 30), add(E.GAIN_CP, 1, 50), add(E.GAIN_EP, 2, 25), target=B.TEAM)
    me = fight["units"][0]
    assert (me["hp"], me["cp"]) == (1, 50) and info["attackees_info"]["0"]["diff_hp"] == -199       # 代价留 1


def test_gain_from_an_attack_goes_to_the_caster():
    fight = two(ep=10)
    _, after, _ = use(fight, [2], add(E.GAIN_CP, 1, 15), add(E.GAIN_EP, 1, 5))
    me = fight["units"][0]
    assert (me["ep"], me["cp"]) == (15, 15) and after[0]["attackees_info"]["0"] == {"is_hit": True, "show_ep_diff": True, "diff_ep": 5, "show_cp_diff": True, "diff_cp": 15}


def test_drains():
    fight = two(hp=100, ep=0)
    info, after, _ = use(fight, [2, 3], add(E.DRAIN_HP, 2, 50), add(E.DRAIN_EP, 1, 20), power=100)
    me, foe = fight["units"][0], fight["units"][2]
    dealt = -sum(a["diff_hp"] for a in info["attackees_info"].values())
    assert me["hp"] == 100 + dealt // 2 and me["ep"] == 20 and foe["ep"] == 30 and "dealt" not in info["attackees_info"]["2"]
    assert after[0]["roles_data_update"]["role_update"]["0"]["hp"] == me["hp"]


def test_drain_counts_only_what_was_there():
    fight = two(hp=100)
    fight["units"][2]["hp"] = 10
    use(fight, [2], add(E.DRAIN_HP, 2, 50), power=100)
    assert fight["units"][0]["hp"] == 105


def test_nothing_happens_on_a_miss():
    fight = two()
    fight["units"][2]["attrs"][13] = 999
    info, after, _ = use(fight, [2], add(E.LOSE_CP, 1, 20), add(E.GAIN_CP, 1, 20), add(E.DRAIN_EP, 1, 5), knock=(K.CASTER, 3))
    assert info["attackees_info"]["2"] == {"is_hit": False} and after == [] and fight["units"][0]["cp"] == 0


def test_fixed_damage_ignores_defence_and_wakes():
    fight = two()
    foe = fight["units"][2]
    foe["attrs"][7] = foe["raw"][7] = 9999
    ST.attach(foe, add(ST.SLEEP, 2))
    info, _, _ = use(fight, [2], add(E.FIXED, 6, 200))
    assert info["attackees_info"]["2"]["diff_hp"] == -200 and foe["hp"] == 800 and not ST.has(foe, ST.SLEEP)


# ---- 即死、复活 ----
def test_instant_death_and_its_resistance():
    fight = two()
    info, _, sent = use(fight, [2], add(E.DEATH))
    assert info["attackees_info"]["2"]["diff_hp"] == -1000 and fight["units"][2]["hp"] == 0
    assert all(order != 2 for order, _ in fight["line"])
    fight = two()
    fight["units"][2]["resist"] = {E.DEATH: 0}
    use(fight, [2], add(E.DEATH))
    assert fight["units"][2]["hp"] == 1000


@pytest.mark.parametrize("chance, hp", [(100, 0), (20, 900)])
def test_petrified_may_shatter_when_hit(chance, hp):
    fight = two()
    ST.attach(fight["units"][2], add(ST.PETRIFY, 2))
    use(fight, [2], add(E.FIXED, 6, 100), petrify_break=chance)
    assert fight["units"][2]["hp"] == hp


def test_revival():
    fight = two()
    ally = fight["units"][1]
    ally["hp"] = ally["cp"] = 0
    fight["line"] = [x for x in fight["line"] if x[0] != 1]
    info, _, sent = use(fight, [1, 0], add(E.REVIVE, 2, 10, 1, 0, 1, 30), add(516, 2, 2, 25), power=100, target=B.TEAM)
    assert (ally["hp"], ally["cp"]) == (200, 30) and info["attackees_info"]["1"]["diff_hp"] == 200 and any(order == 1 for order, _ in fight["line"]) and ST.has(ally, 516)       # 10% + 威力 100
    change = info["attackees_info"]["1"]["status"][0]
    assert change["status_change"] == ST.ADDED and change["status"]["id"] == E.REVIVE
    assert all(json.loads(s[0])["status"]["id"] == 516 for c, _, s in sent if c == ST.APPEND)      # 复活不进状态池


def test_the_fallen_stay_down_without_revival():
    fight = two()
    fight["units"][1]["hp"] = 0
    fight["line"] = [x for x in fight["line"] if x[0] != 1]
    use(fight, [1], add(E.GAIN_HP, 2, 50), power=100, target=B.TEAM)
    assert fight["units"][1]["hp"] == 0


def test_auto_battle_revives_first():
    me, down, hurt = unit(S.PLAYER, (5, 5), order=0), unit(S.PLAYER, (5, 6), order=1, hp=0), unit(S.PLAYER, (4, 5), order=2, hp=300)
    foe = unit(S.ENEMY, (6, 5), order=3)
    heal = {**K.load(B.Design(), B.HEAL), "_expend": 0, "select": 7}
    rise = {**heal, "_id": 99, "select": 15, "cast": 15, "area": 1, "_power": 0, "adds": [add(E.REVIVE, 2, 10)]}
    def picked(*skills):
        return ai.choose(me, [me, down, hurt, foe], skills, K.load(B.Design(), B.NEAR), {(5, 5): 0}, B.RULES, None)["skill"]["_id"]

    assert picked(heal, rise) == 99
    hurt["hp"] = 990
    assert picked(heal, rise) == 99 and picked(heal) == B.NEAR     # 不会复活就照常打，不拿小伤当回复的理由


# ---- 推迟、提前 ----
@pytest.mark.parametrize("resist, late", [(100, True), (0, False)])
def test_delay(resist, late):
    fight = two()
    fight["units"][2]["resist"] = {E.GAIN_DELAY: resist}
    before = dict(map(tuple, fight["line"]))
    info, _, _ = use(fight, [2], add(E.GAIN_DELAY, 25), shift=25)
    now = dict(map(tuple, fight["line"]))
    assert info["attackees_info"]["2"].get("is_delay", False) is late
    assert (now[2] - now[3]) - (before[2] - before[3]) == (25 if late else 0)


def test_haste_on_allies_always_works():
    fight = two()
    fight["line"] = [[0, 0], [2, 5], [3, 6], [1, 40]]
    info, _, _ = use(fight, [1], add(E.LOSE_DELAY, 30), shift=-30, target=B.TEAM)
    assert info["attackees_info"]["1"]["is_delay"] and [o for o, _ in fight["line"]].index(1) == 2


# ---- 击退 ----
def ground(*places):
    return [unit(S.ENEMY, pos, size=size, order=i) for i, (pos, size) in enumerate(places)]


@pytest.mark.parametrize("others, origin, steps, expected", [
    ([], (5, 5), 3, (11, 5)), ([], (5, 5), 30, (16, 5)), ([((10, 5), 0)], (5, 5), 5, (9, 5)), ([((5, 5), 0)], (5, 5), -10, (6, 5)), ([], (5, 5), -10, (5, 5)),
    ([((4, 5), 1)], (4, 5), -10, (6, 5)), ([], (8, 5), 5, (8, 5)), ([], (6, 4), 4, (12, 7))])
def test_push(others, origin, steps, expected):
    units = ground(((8, 5), 0), *others)
    assert G.push(units[0], units, origin, steps) == expected


def test_big_ones_stay_inside():
    units = ground(((8, 5), 1))
    assert G.push(units[0], units, (5, 5), 30) == (15, 5)


def test_pull_reaches_the_client():
    fight = battle([unit(S.PLAYER, (5, 5))], [unit(S.ENEMY, (8, 5)), unit(S.ENEMY, (10, 5)), unit(S.ENEMY, (5, 9), hp=1)])
    info, _, _ = use(fight, [2, 1], knock=(K.CASTER, -10))
    assert [fight["units"][o]["pos"] for o in (1, 2, 3)] == [[6, 5], [7, 5], [5, 9]]
    assert info["attackees_info"]["1"]["new_position"] == {"x": 6, "y": 5}


@pytest.mark.parametrize("note, direction, distance, expected", [("単体", 4, 1, (None, 0)), ("単体", 4, 3, (K.CASTER, 3)), ("大円・吸引", 5, 10, (K.AIM, -10)), ("引き寄せ", 4, -4, (K.CASTER, -4))])
def test_knock_from_the_table(note, direction, distance, expected):
    class Design:
        def row(self, table, rid):
            return {"_text": note}
    assert K._knock(Design(), {"_note1": 1, "_kbDirection": direction, "_kbDistance": distance}) == expected


def test_shift_sums_like_the_client():
    class Design:
        def row(self, table, rid):
            return {"_id": rid, "_case": rid, "_caseParams": [7]}
    row = {"_add1": E.GAIN_DELAY, "_add1_replace": True, "_add1_param": [25], "_add2": E.LOSE_DELAY, "_add2_replace": False, "_add10": E.GAIN_DELAY, "_add10_replace": False}
    assert K._shift(Design(), row) == 18


def test_observe_shows_the_foe():
    info, _, _ = use(two(), [2], add(E.OBSERVE))
    assert info["attackees_info"]["2"]["show_mob_info"] is True


def test_falling_takes_the_casting_circle_away():
    fight = two()
    fight["units"][2].update(hp=1, spelling={"skill": 1, "target": 0, "ally": False, "fallen": False})
    _, _, sent = use(fight, [2], add(E.FIXED, 1, 500))
    assert (215, [2], ["null"]) in [(c, i, s) for c, i, s in sent] and not fight["units"][2]["spelling"]
