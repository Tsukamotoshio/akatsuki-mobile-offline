"""遠征（services/expedition 和 modules/expedition）：许可、派遣、收取、召回，应答形状。不依赖游戏数据，表是假的。"""
import json
import os
import random
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_EXPEDITION, C_MAIL, C_ROLE, S_EXPEDITION    # noqa: E402
from server.modules import expedition as N                         # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import airship as A                           # noqa: E402
from server.services import airship_session as AX                  # noqa: E402
from server.services import bag as B                               # noqa: E402
from server.services import currency as CUR                        # noqa: E402
from server.services import expedition as E                        # noqa: E402

T0 = 1_800_000_000
ROOM, OTHER = 410, 160
STONE, WOOD, TEAR, DROP, ORE = 500, 501, 502, 503, 504
AMY, BEN = "role-local-11", "role-local-12"
CREW = {AMY: {15: 4, 16: 1000}, BEN: {15: 2, 16: 500}}


def trip(eid, section, minutes, world=1):
    return {"_id": eid, "_worldID": world, "_sectionID": section, "_sectionLV": 2000, "_lockCLV": 0, "_costTime": minutes, "_costMira": "9000,30", "_costItem": "502,1,90",
            "_getExp": 250, "_getID1": STONE, "_getCount1": 1, "_getID2": WOOD, "_getCount2": 2, "_dropID": 9}


def cabin(cid, bonus=()):
    slots = (list(bonus) + [(0, 0, 0)] * 5)[:5]
    return {"_id": cid, "_origin_id": cid, "_cabin_rank": 0, "_people_limit": 4, "_add_time_min": 0, "_addition_type": [b[0] for b in slots], "_addition_modifire": [0] * 5,
            "_addition_v1": [b[1] for b in slots], "_addition_v2": [0] * 5, "_addition_limit": [b[2] for b in slots]}


class Design:
    def __init__(self, bonus=()):
        self.tables = {
            "expedition": {r["_id"]: r for r in (trip(1, 50, 15), trip(2, 50, 30), trip(3, 60, 15), trip(4, 70, 15, 2))},
            "training_event": {i: {"_quest": 0} for i in (50, 60, 70)},
            "cabin": {ROOM: cabin(ROOM, bonus), OTHER: cabin(OTHER)}, "crewmod": {}, "cabin_technology": {},
            "itemdrop": {9: {"_type": [2, 2, 0], "_item": [DROP, ORE, 0], "_amount": [1, 3, 0]}},
            "airship_upgrade": {1: {"_id": 1, "_shipRank": 0, "_crewCount": 0, "_storageCount": 0, "_conserveCount": 0, "_backpackCount": 0}},
            "item": {i: {"_id": i, "_class": 2, "_setting": 14, "_storage_stack": 99} for i in (STONE, WOOD, TEAR, DROP, ORE)}, "item_setting": {14: {"_backpack_group": 0}},
            "role": {i: {"_id": i, "_levelGroup": 1} for i in (11, 12)}}

    def table(self, name):
        return self.tables[name]

    def row(self, name, rid):
        return self.tables[name].get(rid)


def save(crew=(AMY, BEN), room=ROOM):
    cab = {"cabin_id": room, "origin_id": room, "slot_id": 1, "level": 0, "crew": list(crew), "tech": [], "produce_line": {}}
    s = {"currencies": {"16": [10000, 0]}, "items": {}, "item_slot_next": 1, "roles_owned": [11, 12], "training_cleared": {"50": 1, "70": 1},
         "ship_bonus": {"1": 0, "2": 0, "6": 0, "crew": 0}, "airship": {**A.new(), "unlocked": [1], "cabins": {"1": cab}}}
    B.grant(s, B.Rules(Design()), TEAR, 1, False)
    return s


class Dice:
    def __init__(self, *rolls):
        self.rolls = list(rolls)

    def random(self):
        return self.rolls.pop(0)


def ship(s, now=T0, design=None, rng=random):
    return A.Ship(design or Design(), s, lambda uid: CREW.get(uid, {}), now, rng=rng)


def refused(fn, *args):
    with pytest.raises(A.Refused):
        fn(*args)


def test_only_places_whose_last_boss_is_beaten_and_one_entry_each():
    assert E.permitted(Design(), save()) == {1: [1], 2: [4]}
    refused(E.start, ship(save()), 1, 3, 0, 0)


def test_start_counts_power_and_luck_and_pays():
    s = save()
    task = E.start(ship(s), 1, 2, 1, 1)
    assert (task["level"], task["luck"], task["rate"], task["end"]) == (1050, 4 + 2 + 30 + 90, 52, T0 + 1800)
    assert CUR.get(s, 16) == 1000 and B.count(s, TEAR, ()) == 0 and A.work_of(s["airship"], AMY) == A.EXPEDITION
    refused(E.start, ship(s), 1, 1, 0, 0)                          # 已经在遠征
    assert E.start(ship(save(), design=Design([(E.POWER_DOWN, 10, 15), (E.LUCK, 5, 9)])), 1, 1, 0, 0)["rate"] == 58
    refused(E.start, ship({**save(), "currencies": {}}), 1, 1, 1, 0)
    refused(E.start, ship(save(crew=())), 1, 1, 0, 0)
    refused(E.start, ship(save(room=OTHER)), 1, 1, 0, 0)


def test_claim_rolls_every_drop():
    s = save()
    E.start(ship(s), 1, 1, 0, 0)
    assert E.claim(ship(s, T0 + 300), 1) == (600, None)
    wait, got = E.claim(ship(s, T0 + 900, rng=Dice(.99, .51, .53)), 1)         # 没有大成功：52% 各掷一次
    assert wait == 0 and not got["great"] and got["drops"] == [(DROP, 1)] and got["fixed"] == [(STONE, 1), (WOOD, 2)] and got["exp"] == 250
    assert B.count(s, WOOD, ()) == 2 and not s["airship"]["expeditions"]
    refused(E.claim, ship(s, T0 + 900), 1)
    E.start(ship(s), 1, 1, 0, 0)
    got = E.claim(ship(s, T0 + 900, Design([(E.DROP_UP, 8, 15)]), Dice(.01, .09, .5)), 1)[1]       # 52 + 50 + 8 = 110%
    assert got["great"] and got["drops"] == [(DROP, 2), (ORE, 3)]


def test_full_bag_mails_the_goods(monkeypatch):
    monkeypatch.setattr(A, "bag_fits", lambda *a: False)
    s = save()
    call(s, "start", 1, 1, 0, 0)
    s["mails"] = [{"uid": str(i)} for i in range(100)]             # 信箱也满：都不动
    assert replies(call(s, "get", 1, at=T0 + 900)[0])[0][0] == [[65535], [1]] and s["airship"]["expeditions"] and "role_lv" not in s
    s["mails"] = []
    out, _ = call(s, "get", 1, at=T0 + 900)
    (letter,) = s["mails"]
    assert letter["items"][str(STONE)] == 1 and letter["items"][str(WOOD)] == 2 and not s["airship"]["expeditions"]
    assert replies(out)[0][0][0] == [531] and replies(out, C_MAIL) == [([[4], [0, 1]], [[]])] and not B.count(s, STONE, ())


# ---- 路由 ----
def call(s, cmd, *args, at=T0):
    done = []
    legacy = {"behavior": lambda uid, rid: 0, "airship_counts": lambda counts: done.append(counts), "expedition_done": lambda levels: done.append(levels),
              "roles_sync": lambda teams: [(C_ROLE, [[257]], [["{}"]])], "level_messages": lambda: []}
    ctx = Ctx(clock=FixedClock(datetime.fromtimestamp(at, timezone.utc)), session=s, design=Design(), legacy=legacy)
    router = Router()
    N.register(router)
    router.dispatch(ctx, Rpc.make(S_EXPEDITION, [[N.M.up[cmd]], list(args)], (), (), [[]]))
    ctx.commit()
    return ctx.out, done


def replies(out, index=C_EXPEDITION):
    return [([list(x) for x in o.u32], [list(x) for x in o.strs]) for o in out if o.index == index]


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    monkeypatch.setattr(AX, "crew_of", lambda design, session: lambda uid: CREW.get(uid, {}))
    monkeypatch.setattr(N, "RoleData", lambda design: None)
    monkeypatch.setattr(N, "gain_xp", lambda design, builder, s, uid, rid, xp: s.setdefault("role_lv", {}).update({uid: {"lv": 2, "xp": xp}}) or (1, 2))


def test_replies():
    s = save()
    assert replies(call(s, "sync")[0]) == [([[528], []], [["[]"]])]
    assert replies(call(s, "allList")[0]) == [([[534], [1, 2]], [["[1]", "[4]"]])] and replies(call(s, "list", 2)[0]) == [([[533], [4]], [["2"]])]
    out, done = call(s, "start", 1, 1, 0, 0)
    ((head, text),) = replies(out)
    assert head == [[529], [1]] and json.loads(text[0][0]) == {"eid": 1, "left_time": 900, "luck_v": 6, "level_v": 1050, "members": {AMY: True, BEN: True}}
    assert [x[1] for x in replies(out, C_ROLE)] == [[['{"id":15,"is_real":true}']]] * 2 and done == [{"cum_expedition": 1}]
    assert json.loads(replies(call(s, "sync", at=T0 + 60)[0])[0][1][0][0])["1"]["left_time"] == 840
    assert replies(call(s, "get", 1, at=T0 + 60)[0]) == [([[531], [840]], [["1"]])]
    out, done = call(s, "get", 1, at=T0 + 900)
    ((head, text),) = replies(out)
    assert head[0] == [531] and head[1][:5] == [1, 1050, 6, 52, 250] and head[1][6:10] == [STONE, 1, WOOD, 2] and len(head[1]) % 2 == 0 and text == [["1"]]
    assert done == [[(11, 1, 2), (12, 1, 2)]] and s["role_lv"][AMY] == {"lv": 2, "xp": 250} and [o for o in out if o.index == C_BACKPACK]
    assert [o.index for o in out][-1] == C_EXPEDITION              # 等级先到，报告书才对
    assert replies(call(s, "get", 1)[0])[0][0] == [[65535], [1]]
    call(s, "start", 1, 1, 0, 0)
    out, _ = call(s, "cancel", 1)
    assert replies(out) == [([[532], [1]], [[]])] and len(replies(out, C_ROLE)) == 2 and not s["airship"]["expeditions"]
