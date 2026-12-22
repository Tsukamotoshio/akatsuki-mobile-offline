"""技能的消耗、范围、会哪些（services/battle/skill）和自动选招（services/battle/ai）。表是编的，不依赖游戏数据。"""
import json
import os
import random
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import ai                              # noqa: E402
from server.services.battle import damage as D                     # noqa: E402
from server.services.battle import ground as G                     # noqa: E402
from server.services.battle import skill as K                      # noqa: E402
from server.services.battle import bonus as BONUS              # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle.turn import AUTO, HALF_AUTO, Turn      # noqa: E402
from server.tests import test_battle_turn as B                     # noqa: E402

ATTRS = {1: 0, 2: 1000, 3: 100, 4: 100, 6: 100, 7: 40, 8: 60, 9: 40, 10: 50, 11: 3, 12: 10, 13: 10, 14: 2}


def unit(side, pos, skills=(), size=0, **now):
    u = S.unit(side, "u", 1, 1, ATTRS, pos, atk=B.NEAR, skills=skills, size=size)
    u.update(now)
    return u


def battle(ours, foes):
    """第一个我方排在队首。"""
    out = {**S.create(ours, 0, foes), "bonus": [BONUS.EMPTY] * 4, "pool": [], "turns": 1, "ready": True, "info": {"type": 0}}
    out["line"].sort(key=lambda x: x[0])
    return out


class Rng(random.Random):
    """总是打中、不暴击、不浮动。"""

    def random(self):
        return 0.5

    def uniform(self, a, b):
        return 0


def turn(fight, **changed):
    sent = []
    act = Turn(fight, lambda sid: K.load(B.Design(), sid), {**B.RULES, **changed}, Rng(1), lambda *m: sent.append(m), lambda won: ["true", "{}", "[]"])
    return act, sent


def shown(sent):
    return json.loads(next(strs for cmd, _, strs in sent if cmd == 225)[0])[0]


def test_rules_file_is_complete():
    assert D.load().keys() == {*B.RULES, "at_bonus", "gift_chance"}


# ---- 消耗 ----
@pytest.mark.parametrize("kind, base, expected", [(0, 30, 30), (1, 100, 150), (1, 50, 75), (2, 20, 40)])
def test_cost_kinds(kind, base, expected):
    me = unit(S.PLAYER, (0, 0), cp=150)
    assert K.cost(me, B.skill(1, _expend=1, _costType=kind, _costBattle=base)) == ("cp", expected)


def test_usable():
    me = unit(S.PLAYER, (0, 0), cp=99, hp=50)
    assert K.cost(me, B.skill(1)) == (None, 0) and K.usable(me, B.skill(1))
    assert not K.usable(me, B.skill(B.SCRAFT)) and K.usable({**me, "cp": 100}, B.skill(B.SCRAFT))
    assert not K.usable(me, B.skill(1, _subType=1))                # 表里不花 CP 的 S クラフト也要 100
    assert not K.usable(me, B.skill(1, _expend=3, _costBattle=50)) and K.usable(me, B.skill(1, _expend=3, _costBattle=49))


# ---- 范围 ----
def test_allowed_follows_the_flags():
    units = battle([unit(S.PLAYER, (0, 0)), unit(S.PLAYER, (1, 0)), unit(S.PLAYER, (2, 0), hp=0)], [unit(S.ENEMY, (3, 0))])["units"]
    found = {flags: [o for o, u in units.items() if K.allowed(units[0], u, flags)] for flags in (K.SELF, K.TEAM, K.TEAM_FALLEN, K.FOE, K.SELF | K.TEAM | K.SELF_FALLEN)}
    assert found == {K.SELF: [0], K.TEAM: [1], K.TEAM_FALLEN: [2], K.FOE: [3], K.SELF | K.TEAM | K.SELF_FALLEN: [0, 1]}


@pytest.mark.parametrize("area, cells", [
    (1, {(5, 5)}),                                                 # 单体：半径 0.5
    (2, {(5 + x, 5 + y) for x in range(-2, 3) for y in range(-2, 3) if x * x + y * y < 6.25}),
    (9, {(x, 5) for x in range(3, 17)}),                           # 直线：从 (2, 5) 往 (5, 5)，不含自己
    (10, {(x, y) for x in range(3, 17) for y in (4, 5, 6)}),
    (999, set())])
def test_inside(area, cells):
    assert {(x, y) for x in range(17) for y in range(17) if K.inside(area, (2, 5), (5, 5), (x, y))} == cells


def test_big_units_are_hit_by_any_of_their_cells():
    me, foe = unit(S.PLAYER, (2, 5)), unit(S.ENEMY, (9, 5), size=1)
    units = battle([me], [foe])["units"].values()
    row = K.load(B.Design(), B.CRAFT)                              # 半径 2
    assert K.hits({**me, "order": 0}, units, row, (6, 5)) and not K.hits({**me, "order": 0}, units, row, (5, 5))


# ---- 会哪些 ----
def test_arts_need_enough_elements_on_one_line():
    need = {"_%sNeed" % e: 0 for e in K.ELEMENTS}
    tables = {
        "orbment": {1: {"_links": ["0,1,2", "0,3", ""]}},
        "item": {i: {"_param1": i} for i in (10, 11, 12)},
        "quartz": {i: {**{"_" + e: 0 for e in K.ELEMENTS}, **v} for i, v in {10: {"_earth": 1}, 11: {"_earth": 1}, 12: {"_water": 2}}.items()},
        "skill": {101: {"_type": 1, "_mobArt": False, **need, "_earthNeed": 2}, 102: {"_type": 1, "_mobArt": False, **need, "_earthNeed": 1, "_waterNeed": 2},
                  103: {"_type": 1, "_mobArt": False, **need, "_earthNeed": 2, "_waterNeed": 2}, 104: {"_type": 1, "_mobArt": True, **need}, 105: {"_type": 0, "_mobArt": False, **need}}}
    design = SimpleNamespace(table=tables.get, row=lambda t, i: tables[t].get(i))
    assert K.arts(design, {"_orbment": 1}, [10, 11, 0, 12, 0, 0, 0]) == [101, 102]      # 103 要的地和水不在同一条线上
    assert K.arts(design, {"_orbment": 9}, [10]) == []


def test_mobs_know_crafts_and_arts_but_not_passives():
    rows = {1: {"_type": 0}, 2: {"_type": 1}, 3: {"_type": 3}}
    role = {"_skill%d" % i: s for i, s in enumerate((1, 0, 3, 2, 0, 0), 1)}
    assert K.of_mob(SimpleNamespace(row=lambda t, i: rows[i]), role) == [1, 2]


def test_heroes_know_visible_crafts_and_their_arts():
    need = {"_%sNeed" % e: 0 for e in K.ELEMENTS}
    skills = {1: {"_type": 0}, 2: {"_type": 0}, 3: {"_type": 4}, 4: {"_type": 0}, 9: {"_type": 1, "_mobArt": False, **need}}
    tables = {"skill": skills, "orbment": {1: {"_links": ["0"]}}, "item": {}, "quartz": {}}
    design = SimpleNamespace(table=tables.get, row=lambda t, i: tables[t].get(i))
    crafts = SimpleNamespace(visible=lambda group, server, rarity, avatar, worn: [(s, s if s in server else None) for s in (1, 2, 3)])
    role = {"_craftGroup": 7, "_rarity": 1, "_avatarId": 1, "_orbment": 1}
    assert K.known(design, role, {"quartz": [0]}, crafts, {"7": {"crafts": [1, 3, 4]}}) == [1, 9]      # 2 没学，3 是指挥，4 看不见


# ---- 出手 ----
@pytest.mark.parametrize("sid", [B.CRAFT, B.SCRAFT])
def test_unpaid_skill_does_nothing_but_still_answers(sid):
    fight = battle([unit(S.PLAYER, (5, 5), cp=10)], [unit(S.ENEMY, (6, 5))])
    act, sent = turn(fight)
    act.attack([1], sid, (6, 5))
    assert [m[0] for m in sent] == [203, 225, 226] and shown(sent)["attackees_info"] == {} and shown(sent)["cost_update"] is not None
    assert fight["units"][0]["cp"] == 10 and fight["units"][1]["hp"] == 1000


def test_craft_costs_cp_and_both_sides_gain():
    fight = battle([unit(S.PLAYER, (5, 5), cp=50)], [unit(S.ENEMY, (6, 5)), unit(S.ENEMY, (7, 5), hp=30, cp=60)])
    act, sent = turn(fight)
    act.attack([1, 2], B.CRAFT, (6, 5))
    info, units = shown(sent), fight["units"]
    assert info["cost_update"]["role_update"] == {"0": {"cp": 30}}
    assert units[0]["cp"] == 40 and units[1]["cp"] == 10 and units[1]["hp"] == 800 and (units[2]["hp"], units[2]["cp"]) == (0, 0)
    assert info["roles_data_update"]["role_update"]["1"] == {"hp": 800, "ep": 100, "cp": 10} and "gain" not in info["attackees_info"]["1"]
    act, _ = turn(battle([unit(S.PLAYER, (5, 5))], [unit(S.ENEMY, (6, 5))]), cp_big_share=20)
    act.attack([1], B.NEAR, (6, 5))
    assert act.battle["units"][0]["cp"] == act.battle["units"][1]["cp"] == 15              # 20% 血，算大的一下


@pytest.mark.parametrize("cp, lost", [(100, 400), (199, 400), (200, 600)])
def test_scraft_takes_all_cp_and_hits_harder_when_full(cp, lost):
    fight = battle([unit(S.PLAYER, (5, 5), cp=cp)], [unit(S.ENEMY, (6, 5))])
    turn(fight)[0].attack([1], B.SCRAFT, (6, 5))
    assert fight["units"][0]["cp"] == 0 and fight["units"][1]["hp"] == 1000 - lost


def test_art_is_paid_on_release_and_does_not_move():
    fight = battle([unit(S.PLAYER, (5, 5))], [unit(S.ENEMY, (12, 5)), unit(S.ENEMY, (15, 5))])
    act, sent = turn(fight)
    act.spell(B.ART, (12, 5))
    me = fight["units"][0]
    assert [m[0] for m in sent] == [205, 225, 226] and sent[0][1] == [0] and json.loads(sent[0][2][0])["target_battle_order"] == 2
    assert me["ep"] == 100 and me["spelling"] == {"skill": B.ART, "target": 1, "ally": False, "fallen": False, "cost": 20}
    fight["line"].sort(key=lambda x: x[0])
    act.attack([1], B.NEAR, (12, 5))                                # 发动用的是咏唱的技能，不看客户端给的号
    assert me["ep"] == 80 and me["pos"] == [5, 5] and me["spelling"] is None and fight["units"][1]["hp"] < 1000


def test_spell_on_a_cell_keeps_the_point():
    fight = battle([unit(S.PLAYER, (5, 5))], [unit(S.ENEMY, (12, 5))])
    act, sent = turn(fight)
    act.spell(B.FIELD_ART, (11, 6))
    info = json.loads(sent[0][2][0])
    assert info["target_point"] == {"x": 11, "y": 6} and info["target_battle_order"] == 0


def test_fallen_target_is_replaced_before_the_turn_ends():
    caster = unit(S.PLAYER, (5, 5), spelling={"skill": B.ART, "target": 2, "ally": False, "fallen": False})
    fight = battle([unit(S.PLAYER, (6, 5)), caster], [unit(S.ENEMY, (7, 5), hp=1), unit(S.ENEMY, (9, 9))])
    act, sent = turn(fight)
    act.attack([2], B.NEAR, (7, 5))
    assert [m[0] for m in sent] == [203, 225, 215, 226] and sent[2][1] == [1] and json.loads(sent[2][2][0])["target_battle_order"] == 4


def test_heal_reaches_the_living_only():
    fight = battle([unit(S.PLAYER, (5, 5), cp=50), unit(S.PLAYER, (6, 5), hp=100), unit(S.PLAYER, (5, 6), hp=0)], [unit(S.ENEMY, (12, 5))])
    act, sent = turn(fight)
    act.attack([0, 1, 2, 3], B.HEAL, (6, 5))
    assert [u["hp"] for u in fight["units"].values()] == [1000, 200, 0, 1000] and fight["units"][0]["cp"] == 20
    assert set(shown(sent)["attackees_info"]) == {"0", "1"} and shown(sent)["attackees_info"]["1"]["diff_hp"] == 100


def test_sbreak_jumps_the_queue_and_drops_the_spell():
    caster = unit(S.PLAYER, (5, 5), cp=100, spelling={"skill": B.ART, "target": 2, "ally": False, "fallen": False})
    fight = battle([unit(S.PLAYER, (6, 5), cp=99), caster], [unit(S.ENEMY, (7, 5), cp=200)])
    act, sent = turn(fight)
    act.sbreak(0), act.sbreak(2), act.sbreak(7)
    assert [m[:2] for m in sent] == [(210, [0])] * 3 and fight["line"][0][0] == 0 and caster is not fight["units"][1]
    act.sbreak(1)
    assert sent[-1][:2] == (210, [1]) and fight["line"][0][0] == 1 and fight["units"][1]["spelling"] is None and act.expects(1)
    assert fight["sbreak"] == 1                                    # 这时掉线，续战要告诉客户端
    act.attack([2], B.SCRAFT, (7, 5))
    assert fight["sbreak"] is None


# ---- 选招 ----
def pick(me, others, foes, rng=None, **changed):
    fight = battle([me, *others], foes)
    units = list(fight["units"].values())
    mine = units[0] if me["side"] == S.PLAYER else units[-1]
    return ai.choose(mine, units, [K.load(B.Design(), s) for s in mine["skills"]], K.load(B.Design(), mine["atk"]),
                     G.walkable(mine, S.on_field(fight)), {**B.RULES, **changed}, rng or Rng(1))


def test_auto_uses_scraft_then_saves_up():
    foes = [unit(S.ENEMY, (6, 5)), unit(S.ENEMY, (12, 12))]
    known = (B.CRAFT, B.SCRAFT)
    assert pick(unit(S.PLAYER, (5, 5), known, cp=100), [], foes)["skill"]["_id"] == B.SCRAFT
    assert pick(unit(S.PLAYER, (5, 5), known, cp=95), [], foes)["skill"]["_id"] == B.NEAR
    assert pick(unit(S.PLAYER, (5, 5), (B.CRAFT, B.HEAL_SCRAFT), cp=150), [], [foes[0], unit(S.ENEMY, (7, 5))])["skill"]["_id"] == B.CRAFT     # 不会打人的 S クラフト不攒
    foes[1]["pos"] = [7, 5]
    assert pick(unit(S.PLAYER, (5, 5), known, cp=80), [], foes)["skill"]["_id"] == B.CRAFT       # 一次打两个
    assert pick(unit(S.PLAYER, (5, 5), known, cp=10), [], foes)["skill"]["_id"] == B.NEAR


def test_auto_heals_the_wounded_first():
    hurt, foes = unit(S.PLAYER, (6, 5), hp=300), [unit(S.ENEMY, (4, 5))]
    found = pick(unit(S.PLAYER, (5, 5), (B.HEAL, B.SCRAFT), cp=100), [hurt], foes)
    assert found["skill"]["_id"] == B.HEAL and 1 in found["targets"]
    assert pick(unit(S.PLAYER, (5, 5), (B.HEAL, B.SCRAFT), cp=100), [{**hurt, "hp": 600}], foes)["skill"]["_id"] == B.SCRAFT


def test_foes_mix_skills_and_attacks():
    foe = unit(S.ENEMY, (6, 5), (B.CRAFT,), cp=100)
    rng, used = random.Random(1), {}
    for _ in range(200):
        fight = battle([unit(S.PLAYER, (5, 5)), unit(S.PLAYER, (7, 5))], [foe])
        units = list(fight["units"].values())
        plan = ai.choose(units[2], units, [K.load(B.Design(), B.CRAFT)], K.load(B.Design(), B.NEAR), G.walkable(units[2], units), B.RULES, rng)
        used.setdefault(plan["skill"]["_id"], set()).add(tuple(plan["targets"]))
    assert used == {B.CRAFT: {(0, 1)}, B.NEAR: {(0,), (1,)}}


def test_half_auto_only_attacks():
    def run(mode):
        fight = battle([unit(S.PLAYER, (5, 5), (B.SCRAFT,), cp=200)], [unit(S.ENEMY, (6, 5))])
        act, sent = turn(fight)
        act.act(mode)
        return shown(sent)["skill"]
    assert run(HALF_AUTO) == B.NEAR and run(AUTO) == B.SCRAFT


def test_nothing_in_reach_walks_to_the_nearest():
    fight = battle([unit(S.PLAYER, (0, 5), (B.CRAFT,), cp=50)], [unit(S.ENEMY, (15, 5)), unit(S.ENEMY, (16, 16))])
    act, sent = turn(fight)
    act.act(AUTO)
    assert sent[0][0] == 206 and json.loads(sent[0][2][0]) == {"x": 3, "y": 5}
