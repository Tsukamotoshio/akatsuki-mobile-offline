"""AT 奖励。不读导出数据。"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import bonus as B                     # noqa: E402
from server.services.battle import damage as D                    # noqa: E402
from server.services.battle import effect as E                    # noqa: E402
from server.services.battle import note as N                      # noqa: E402
from server.services.battle import state as S                     # noqa: E402
from server.services.battle import status as ST                   # noqa: E402
from server.services.battle import trigger as Q                   # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit     # noqa: E402
from server.tests.test_battle_turn import ADDING, CRAFT, HEAL, POOL      # noqa: E402


class Design:
    ROWS = {"at_bonus": {2: {"_case": 0, "_icon": 1100, "_num": 0}, 4: {"_case": 1, "_icon": 1101, "_num": 50}, 109: {"_case": 21, "_icon": 1109, "_num": 0}},
            "status": {902: {"_id": 902, "_case": E.GAIN_HP, "_caseParams": [2, 50, 0, 0, 0, 0]}}}

    def row(self, table, rid):
        return self.ROWS[table][rid]


def slot(case, gives=None, value=0):
    return next(x for x in POOL if x["case"] == case and (not gives or x["add"]["case"] == gives and x["add"]["params"][1] == value))


def fight(front, **foe):
    b = battle([unit(S.PLAYER, (0, 0), skills=[CRAFT, HEAL], cp=100)], [unit(S.ENEMY, (1, 0), **foe), unit(S.ENEMY, (9, 9))])
    b["bonus"] = [front, B.EMPTY, B.EMPTY, B.EMPTY]
    return b


def hit(b, targets=(1,), skill=CRAFT):
    t, sent = turn(b)
    t.attack(list(targets), skill, (1, 0))
    return next(json.loads(strs[0]) for cmd, _, strs in sent if cmd == 225)[0]["attackees_info"]


def test_the_pool():
    pool = B.pool(Design(), {"at_bonus": [[2, 5], [4, 3], [109, 0]]})
    assert [(x["id"], x["case"], x["weight"]) for x in pool] == [(2, B.NONE, 5), (4, B.HEAL, 3), (109, B.RUSH, 0)]
    assert pool[1]["add"] == {"id": 902, "case": E.GAIN_HP, "params": [2, 50, 0, 0, 0, 0]}
    assert {B.roll(pool, random.Random(i))["id"] for i in range(50)} == {2, 4} and B.roll([], None) is B.EMPTY


def test_the_rules_only_use_known_kinds():
    assert all(weight >= 0 for _, weight in D.load()["at_bonus"])


@pytest.mark.parametrize("case, value, key, before, after", [(E.GAIN_HP, 50, "hp", 300, 800), (E.GAIN_HP, 50, "hp", 900, 1000), (E.GAIN_EP, 10, "ep", 20, 30), (E.GAIN_CP, 50, "cp", 20, 70)])
def test_heals_when_the_turn_comes(case, value, key, before, after):
    b = fight(slot(B.HEAL, case, value))
    me = b["units"][0]
    me[key], b["ready"] = before, False
    t, sent = turn(b)
    t.start()
    info, = json.loads(sent[-1][2][0])
    assert me[key] == after and info["attackees_info"]["0"]["diff_" + key] == after - before and info["roles_data_update"]["role_update"]["0"][key] == after
    t.start()                                                      # 重复的 109 不再给
    assert me[key] == after and sent[-1][2] == ["[]"]


def test_critical():
    assert hit(fight(slot(B.CRITICAL)))["1"]["is_critical"]
    left = []
    for front in (B.EMPTY, slot(B.CRITICAL)):
        b = fight(front)
        b["units"][0]["hp"] = 1
        left.append(hit(b, [0], HEAL)["0"]["diff_hp"])
    assert left[1] == int(left[0] * 1.5)


@pytest.mark.parametrize("resist, down", [({}, True), ({E.DEATH: 0}, False)])
def test_death(resist, down):
    b = fight(slot(B.DEATH), resist=resist)
    hit(b)
    assert (b["units"][1]["hp"] <= 0) == down


def test_guard():
    """打出去的都被挡住，对方的护盾不用掉；只管自己这一手。"""
    b = fight(slot(B.GUARD))
    foe = b["units"][1]
    ST.attach(foe, {**N._plain(768, (0,)), "id": 9, "cap": 1}, 1)
    out = hit(b)["1"]
    assert out["is_guard"] and foe["hp"] == 1000 and foe["status"][0]["used"] == 0
    assert hit(fight(B.EMPTY))["1"].get("is_guard") is None


def test_rush():
    b = fight(slot(B.RUSH))
    turn(b)[0].wait()
    assert b["line"][0] == [0, 0] or b["line"][0][1] == 0 and [0, 0] in b["line"]
    b["line"].sort(key=lambda x: x[0])
    b["ready"] = True
    turn(b)[0].wait()                                              # 用掉了，这次照常
    assert dict(b["line"])[0] > 0


def test_belongs_to_the_place():
    """一手用掉一格，末尾补一格。"""
    b = fight(B.EMPTY)
    b["bonus"], b["pool"] = [B.EMPTY, slot(B.GUARD), slot(B.RUSH), slot(B.DEATH)], [slot(B.CRITICAL)]
    t, sent = turn(b)
    t.wait()
    assert [x["case"] for x in b["bonus"]] == [B.GUARD, B.RUSH, B.DEATH, B.CRITICAL]
    assert json.loads(sent[-1][2][1]) == {"id": slot(B.CRITICAL)["id"], "on_turn_start": False}


@pytest.mark.parametrize("when", [Q.USE, Q.HIT])
def test_guard_stops_the_extra_hits(when):
    """触发的追加伤害也挡；对方挨打还手的不归这一格管。"""
    b = fight(slot(B.GUARD))
    me, foe = b["units"][0], b["units"][1]
    extra = N._plain(E.EXTRA, (0, 100, 2, 0, 0, 0))
    me["triggers"], foe["triggers"] = [Q.make(when, [(Q.FOE, extra)], guarded=True)], [Q.make(Q.HURT, [(Q.FOE, extra)], guarded=True)]
    hit(b)
    assert foe["hp"] == 1000 and me["hp"] < 1000


def test_critical_revival():
    left = []
    for front in (B.EMPTY, slot(B.CRITICAL)):
        b = fight(front)
        b["units"][0]["hp"] = 1
        sid = ADDING + E.REVIVE
        left.append(hit(b, [0], sid)["0"]["diff_hp"] + 1)
    assert left[1] == int(left[0] * 1.5)


def test_the_glow_goes_out():
    """拿了回复以后待机，光效也要收掉。"""
    b = fight(slot(B.HEAL, E.GAIN_CP, 10))
    b["ready"] = False
    t, sent = turn(b)
    t.start()
    given = json.loads(sent[-1][2][0])[0]["attackees_info"]["0"]["status"][0]
    t.wait()
    ticks = json.loads(next(strs for cmd, _, strs in sent if cmd == 225)[1])
    assert [x["extra_status"] for x in ticks] == [{"0": [{**given, "status_change": ST.REMOVED}]}]


@pytest.mark.parametrize("before", [True, False])
def test_sbreak_and_the_bonus(before):
    """109 之前插进来，回复归插队的人；之后插进来，已经给过了，这一格由他用掉。"""
    b = battle([unit(S.PLAYER, (0, 0), cp=100), unit(S.PLAYER, (2, 0), cp=100)], [unit(S.ENEMY, (9, 9))])
    b["bonus"], b["ready"] = [slot(B.HEAL, E.GAIN_CP, 10), slot(B.GUARD), B.EMPTY, B.EMPTY], False
    t, _ = turn(b)
    if before:
        t.sbreak(1)
    t.start()
    if not before:
        t.sbreak(1)
        t.start()
    t.wait()
    assert [b["units"][o]["cp"] for o in (0, 1)] == ([100, 110] if before else [110, 100]) and b["bonus"][0]["case"] == B.GUARD
