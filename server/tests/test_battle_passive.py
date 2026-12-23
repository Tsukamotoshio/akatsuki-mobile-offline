"""常驻加成（services/battle/passive.py）：从哪来、开战给谁、指挥者倒下、复活、免疫。数据是编的。"""
import os
import random
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import effect as E                     # noqa: E402
from server.services.battle import passive as P                    # noqa: E402
from server.services.battle import skill as K                      # noqa: E402
from server.services.battle import start                           # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import status as ST                    # noqa: E402
from server.services.craft import Crafts                           # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit      # noqa: E402

RULES = {"status_chance": 30}
STR_UP, STR_DOWN, SPD_UP, HP_UP = (next(c for c, change in ST.CHANGES.items() if change == want) for want in ((6, 1), (6, -1), (S.SPD, 1), (S.MAX_HP, 1)))
SELF, ALLIES = K.SELF, K.SELF | K.TEAM


def add(case, value=10, sid=None, turns=0, chance=100, blocks=()):
    params = [value, 0, 0, 0, 0, 0] if case in E.DELAYS else [0, value, 0, 0, 0, 0] if case in E.INSTANT else [turns, 0, value, 0, 0, 0]
    return {"id": sid or case, "case": case, "params": params, "chance": chance, "bonus": 0, "without": [], "cures": (), "cap": 0, "bound": 0, "blocks": list(blocks), "harmful": ST.harmful(case, params)}


def passive(*adds, cast=SELF):
    return {"_type": K.PASSIVE, "cast": cast, "adds": list(adds)}


def command(*adds, cast=ALLIES):
    return {"_type": K.AURA, "cast": cast, "adds": list(adds)}


def setup(skills, ours=((),), foes=((),)):
    """每人带着的技能 id。单位的 STR、SPD、最大 HP 见 test_battle_skill.unit。"""
    b = battle([unit(S.PLAYER, (i, 10)) for i in range(len(ours))], [unit(S.ENEMY, (i, 0)) for i in range(len(foes))])
    for u, own in zip(b["units"].values(), (*ours, *foes)):
        u["passives"] = list(own)
    P.opening(b, skills.get, RULES, random.Random(0))
    return b


def ids(b):
    return [[s["id"] for s in u["status"]] for u in b["units"].values()]


def rejoin(b, skills, revived=(), expired=()):
    return P.rejoin(b, skills.get, list(revived), set(expired), RULES, random.Random(0))


# ---- 开战 ----
def test_guild_skills_reach_everyone_once(monkeypatch):
    skills = {1: passive(add(STR_UP), cast=ALLIES), 2: passive(add(STR_DOWN), cast=K.FOE), 3: passive()}
    monkeypatch.setattr(start.K, "load", lambda design, sid: skills[sid])
    b = battle([unit(S.PLAYER, (i, 10)) for i in range(3)], [unit(S.ENEMY, (0, 0))])
    ours = [u for u in b["units"].values() if u["side"] == S.PLAYER]
    ours[0]["hp"] = 0
    start.support(None, ours, [1, 2, 3])
    P.opening(b, skills.get, RULES, random.Random(0))
    assert ids(b) == [[], [STR_UP], [STR_UP], [STR_DOWN]]


def test_who_gets_what():
    skills = {1: passive(add(STR_UP)), 2: command(add(SPD_UP)), 3: command(add(STR_DOWN), cast=K.FOE)}
    b = setup(skills, ours=((1, 2, 3), ()), foes=((),))
    assert ids(b) == [[STR_UP, SPD_UP], [SPD_UP], [STR_DOWN]]
    me, ally, foe = b["units"].values()
    assert me["attrs"][6] == me["raw"][6] + 10 and ally["attrs"][S.SPD] == ally["raw"][S.SPD] + 10 and foe["attrs"][6] == foe["raw"][6] - 10


def test_the_same_status_counts_once_and_the_stronger_stays():
    skills = {1: command(add(STR_UP, 10)), 2: command(add(STR_UP, 30)), 3: command(add(STR_UP, 5, sid=99))}
    b = setup(skills, ours=((1,), (2,), (1, 3)))
    assert [[(s["id"], s["params"][2]) for s in u["status"]] for u in b["units"].values()][:3] == [[(STR_UP, 30), (99, 5)]] * 3


def test_full_health_follows_the_new_limit_and_wounds_stay():
    skills = {1: command(add(HP_UP, 50))}
    fresh, hurt = (unit(S.PLAYER, (i, 10)) for i in range(2))
    S.change(hurt, hp=-7)
    b, left = battle([fresh, hurt], [unit(S.ENEMY, (0, 0))]), hurt["hp"]
    b["units"][0]["passives"] = [1]
    P.opening(b, skills.get, RULES, random.Random(0))
    assert b["units"][0]["hp"] == b["units"][0]["attrs"][S.MAX_HP] == b["units"][0]["raw"][S.MAX_HP] + 50 and b["units"][1]["hp"] == left


def test_order_of_action_follows_the_raised_speed_and_the_head_start():
    b = setup({1: passive(add(SPD_UP, 20))}, ours=((), (1,)))
    assert b["line"][0] == [1, 0] and b["line"][1][1] > 0
    b = setup({1: passive(add(E.LOSE_DELAY, 99))}, ours=((), ()), foes=((1,),))
    assert b["line"][0] == [2, 0] and b["line"][1][1] > 0


@pytest.mark.parametrize("over, expected", [({}, 120), ({"hp": 0}, 120), ({"hp": 10}, 110), ({"hp": 50}, 120)])
def test_hp_carries_over_from_the_last_battle(over, expected):
    b = battle([unit(S.PLAYER, (0, 10))], [unit(S.ENEMY, (0, 0))])
    me = b["units"][0]
    me["attrs"][S.MAX_HP] = me["raw"][S.MAX_HP] = me["hp"] = 100
    me.update(passives=[1], over=over)
    P.opening(b, {1: passive(add(HP_UP, 20))}.get, RULES, random.Random(0))
    assert me["hp"] == expected and "over" not in me


def test_opening_gives_cp_once():
    b = setup({1: passive(add(E.GAIN_CP, 25))}, ours=((1,), ()))
    assert b["units"][0]["cp"] - b["units"][1]["cp"] == 25 and ids(b)[0] == []


# ---- 免疫 ----
@pytest.mark.parametrize("rate, lands", [(0, False), (50, True), (100, True)])
def test_immunity_scales_the_chance(rate, lands):
    foe = unit(S.ENEMY, (0, 0))
    ST.attach(foe, add(ST.BASIC, sid=7, blocks=[[0, ST.POISON, rate]]))
    assert ST.lands(add(ST.POISON), foe, RULES, 49) == lands and ST.lands(add(ST.POISON), foe, RULES, 51) == (rate == 100)
    assert ST.lands(add(ST.STUN), foe, RULES, 99)


def test_immunity_comes_before_the_enemy_command():
    skills = {1: command(add(STR_DOWN), cast=K.FOE), 2: passive(add(ST.BASIC, sid=7, blocks=[[0, STR_DOWN, 0]]))}
    assert ids(setup(skills, ours=((1,),), foes=((2,), ()))) == [[], [7], [STR_DOWN]]


def test_a_companion_takes_away_the_price():
    skills = {1: passive(add(STR_UP, 50), add(STR_DOWN, 50)), 2: command(add(ST.BASIC, sid=7, blocks=[[STR_DOWN, 0, 0]]))}
    alone, together = setup(skills, ours=((1,), ())), setup(skills, ours=((1,), (2,)))
    assert [b["units"][0]["attrs"][6] - b["units"][0]["raw"][6] for b in (alone, together)] == [0, 50]


def test_foes_get_nothing_good():
    assert ids(setup({1: passive(add(STR_UP), add(STR_DOWN), cast=K.FOE)}, ours=((1,),))) == [[], [STR_DOWN]]


def test_immunity_to_delays_is_good():
    design = SimpleNamespace(row=lambda *a: None)
    assert not ST._strips(design, [{"_statusId": 0, "_statusCase": E.GAIN_DELAY}])


def test_a_lasting_group_blocks_and_an_instant_one_only_removes():
    class Table:
        def row(self, table, sid):
            return {"_id": 7, "_case": ST.BASIC, "_caseParams": [0] * 6, "_excludingGroupId": 5, "_event": 0, "_eventCounterCap": 0} if table == "status" and sid == 7 else None

        def table(self, name):
            return {1: {"_group": 5, "_groupSubset": 0, "_statusId": 0, "_statusCase": ST.POISON, "_groupParams": [30]}} if name == "status_group" else {}

    def adds(kind, turns):
        row = {"_id": 1, "_type": kind, **{"_add%d" % n: 0 for n in range(1, 13)}, "_add1": 7, "_add1_replace": True, "_add1_param": [turns, 0, 0]}
        return ST.adds(Table(), row)[0]["blocks"]

    blocks = [[0, ST.POISON, 30]]
    assert (adds(K.PASSIVE, 0), adds(K.CRAFT, 0), adds(K.CRAFT, 3), adds(K.PASSIVE, -1)) == (blocks, [], blocks, [])


@pytest.mark.parametrize("text, case, expected", [
    ("戦闘開始時、30%の確率で「完全防御」", 768, 30),
    ("1.STR+10%\n2.戦闘開始時、20%の確率で「状態異常無効」", ST.BASIC, 20),
    ("1.戦闘開始時、20%の確率で「完全防御」\n2.「状態異常無効」", ST.BASIC, 100),
    ("攻撃時、30%の確率で「完全防御」", 768, 100)])
def test_chance_at_the_opening(text, case, expected):
    assert ST.at_opening(text, case) == expected


def test_an_ailment_the_passive_does_not_name_always_lands():
    notes = ["戦闘開始時、敵全体に「導力遮断」を付与する", "", ""]
    assert (ST.chance(notes, ST.SLEEP), ST.chance(notes, ST.SLEEP, unsaid=100), ST.chance(["30%の確率で睡眠"], ST.SLEEP, unsaid=100)) == ("status_chance", 100, 30)


# ---- 倒下和复活 ----
def test_commands_end_with_their_holder_and_come_back_with_them():
    skills = {1: command(add(STR_UP)), 2: passive(add(SPD_UP))}
    b = setup(skills, ours=((1, 2), ()))
    holder, ally = b["units"][0], b["units"][1]
    S.change(holder, hp=-holder["hp"])
    ST.remove(holder)
    assert list(rejoin(b, skills)) == [1] and ally["status"] == [] and ally["attrs"] == ally["raw"]
    S.change(holder, hp=5)
    assert set(rejoin(b, skills, [0])) == {0, 1} and ids(b)[:2] == [[STR_UP, SPD_UP], [STR_UP]]
    assert rejoin(b, skills) == {}


def test_another_holder_takes_over_without_costing_health():
    skills = {1: command(add(HP_UP, 50)), 2: command(add(HP_UP, 30))}
    b = setup(skills, ours=((1,), (2,), ()))
    holder, last = b["units"][0], b["units"][2]
    last["wither"] = 50                                            # 回复减半的场合，还回来的不算回复
    S.change(holder, hp=-holder["hp"])
    ST.remove(holder)
    assert [what for what, _ in rejoin(b, skills)[2]] == [ST.REMOVED, ST.ADDED]
    assert last["status"][0]["src"] == 1 and last["hp"] == last["attrs"][S.MAX_HP] == last["raw"][S.MAX_HP] + 30


def test_only_what_lasts_the_battle_comes_back():
    skills = {1: passive(add(STR_UP), add(SPD_UP, turns=3), {**add(HP_UP), "cap": 2}, add(ST.BASIC, sid=7, chance=20, blocks=[[0, 5, 0]]))}
    b = setup(skills, ours=((1,), ()))
    ST.remove(b["units"][0])
    rejoin(b, skills, [0])
    assert ids(b)[0] == [STR_UP]


def test_a_short_boost_does_not_cost_the_lasting_one():
    skills = {1: passive(add(STR_UP, 20))}
    b = setup(skills, ours=((1,),))
    me = b["units"][0]
    assert ST.attach(me, add(STR_UP, 5, turns=2)) == [] and me["attrs"][6] == me["raw"][6] + 20
    ST.attach(me, add(STR_UP, 60, turns=1))
    assert me["attrs"][6] == me["raw"][6] + 60
    gone = {(0, s["id"]) for _, s in ST.tick(me)}
    rejoin(b, skills, expired=gone)
    assert me["attrs"][6] == me["raw"][6] + 20 and me["status"][0]["params"][0] == 0


# ---- 从哪来 ----
def test_sources_of_a_hero():
    skills = {sid: {"_type": kind, "_skillGroup": sid} for sid, kind in {1: 0, 2: 3, 3: 4, 4: 3, 5: 3, 6: 3, 7: 1, 8: 3, 9: 3, 10: 3}.items()}
    tables = {"skill": skills, "avatarbonus": {1: {"_avatarIDs": [70, 71, 0], "_skillId": 5}, 2: {"_avatarIDs": [70, 72], "_skillId": 10}},
              "item": {50: {"_param1": 60, "_param2": 33}}, "equipment": {60: {"_add1": 6, "_add2": 7, "_add3": 0}, 61: {"_add1": 9, "_add2": 0, "_add3": 0}},
              "kizuna_group": {}, "kizuna": {}}
    design = SimpleNamespace(table=lambda name: tables[name], row=lambda name, i: tables[name].get(i))
    worn = []
    crafts = SimpleNamespace(visible=lambda *a: worn.append(a[-1]) or [(1, 1), (2, None), (3, 3), (4, 4)], group_of=lambda sid: sid)
    role = {"_craftGroup": 7, "_rarity": 5, "_avatarId": 70, "_roleGroup": 1}
    data = {"avatar": {"70": 0, "71": 3}, "equipment": [61, 0, 0], "equipment_item": {"1": {"iid": 50}}}
    assert P.of_hero(design, role, data, crafts, {}) == [2, 3, 4, 5, 9, 6] and worn == [{33}]       # 1、7 是主动的，10 缺一件衣装
    assert P.of_mob(design, {"_addSkills": [1, 3, 0, 8]}) == [3, 8]


def test_gear_teaches_the_craft_itself():
    row = {"_id": 1, "_group": 7, "_skill": 5, "_condition1": 5, "_cond1Param1": 33, "_condition2": 0, "_cond2Param1": 0, "_condition3": 0, "_cond3Param1": 0}
    crafts = Crafts(SimpleNamespace(table=lambda name: {5: {"_skillGroup": 5}} if name == "skill" else {1: row}))
    assert crafts.visible(7, [], 1, 0) == [] and crafts.visible(7, [], 1, 0, {33}) == [(5, 5)]


def test_the_turn_reports_what_the_fallen_commander_took_along():
    """指挥者被打倒：同伴的图标、状态池都收到。"""
    skills = {1: command(add(STR_UP))}
    b = setup(skills, ours=((1,), ()))
    t, sent = turn(b)
    t.skill = lambda sid: skills.get(sid) or {"_delay": 0}
    holder = b["units"][0]
    S.change(holder, hp=-holder["hp"])
    t._finish(20, [])
    removed = [m for m in sent if m[0] == ST.REMOVE]
    assert {m[2][0] for m in removed} == {u["uid"] for u in b["units"].values() if u["side"] == S.PLAYER}
    assert any('"extra_status":{"1":[{"status_change":2' in m[2][1] for m in sent if m[0] == 225)
