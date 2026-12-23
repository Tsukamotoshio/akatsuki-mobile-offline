"""レイドバトル（services / modules challenge、legacy_bridge.install_challenge）。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CHALLENGE, C_CURRENCY, S_CHALLENGE   # noqa: E402
from server.modules import challenge as N                          # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import challenge as CH                        # noqa: E402

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone(timedelta(hours=9)))           # 周一
DAY = date(2026, 12, 21)
FULL = 25_000_000


def tier(tid, kind, lower, *items):
    return tid, {"_id": tid, "_rewardType": kind, "_lower": lower, "_idList": [i for i, _ in items] + [0], "_countList": [n for _, n in items] + [0]}


TABLES = {
    "challenge_reward": dict([tier(1, 4, 1, (8056, 1), (261, 2)), tier(31, 3, 5000000, (1113, 60)), tier(30, 3, 2500000, (1113, 40), (241, 5)),
                              tier(210, 5, 20000, (255, 1)), tier(211, 5, 40000, (255, 2))]),
    "role": {r: {"_spd": 78.0, "_hp": 22000000.0 if r <= 1000037 else 1000000.0, "_commonAtk": 24271, "_avatarId": 0, "_skill3": r + 5} for r in range(1000031, 1000059)},
    "item": {i: {"_id": i, "_class": 0, "_type": 0, "_storage_stack": 999} for i in (8056, 261, 1113, 241, 255)},
    "skill": {CH.LIMITER: {"_add1_param": [30, 0, 0, 0, 0, 0]}},
    "mob_group": {90000 + i: {"_mobClass": 2} for i in range(1, 8)},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


D = Design()


def state(**kw):
    return {"day": DAY.isoformat(), "free": 0, "paid": 0, "best": 0, "damage": 0, "guild_damage": 0, "pending": [], **kw}


def call(session, cmd, ints=(), at=NOW, battles=None):
    router = Router()
    N.register(router)
    legacy = {"raid_battle": lambda spec: battles.append(spec), "team": lambda: "[[],[]]", "role_extra": lambda *a: None}
    ctx = Ctx(FixedClock(at), session, design=D, legacy=legacy)
    return [(r.index, r.u32[0][0], list(r.s32[0]) if r.s32 else [], list(r.strs[0]) if r.strs else []) for r in
            router.dispatch(ctx, Rpc.make(S_CHALLENGE, u32=[[cmd]], s32=[list(ints)]))]


def test_spec_is_the_weekday_boss_with_its_minions():
    spec = CH.battle_spec(D, DAY)
    assert spec["roles"] == [1000031, 1000038, 1000039, 1000040] and spec["group"] == 90001 and spec["scene"] == 18
    assert sum(spec["hps"]) == FULL
    assert (spec["source"], spec["type"], spec["ai_skill"], spec["final"]["turns"], spec["final"]["skill"]) == ("raid", 2, 100, 30, 1000036)
    assert CH.battle_spec(D, DAY + timedelta(days=1))["roles"] == [1000033, 1000044, 1000045, 1000046]      # 周二 火
    assert CH.battle_spec(D, DAY + timedelta(days=6))["roles"] == [1000037, 1000056, 1000057, 1000058]      # 周日 幻


def test_three_free_tries_then_bc_that_gets_dearer():
    s = {"currencies": {"1": [400, 0]}}
    for left in (2, 1, 0):
        assert CH.fight(s, DAY, True) == []                                     # 还有免费次数：标了花 BC 也不收
        assert CH.sync_ints(s[CH.KEY], NOW)[2] == left
    with pytest.raises(CH.Refused) as e:
        CH.fight(s, DAY, False)
    assert e.value.text == CH.NO_TRIES
    for left in (350, 250, 50):
        CH.fight(s, DAY, True)
        assert s["currencies"]["1"][0] == left
    assert CH.sync_ints(s[CH.KEY], NOW)[5] == 350
    with pytest.raises(CH.Refused) as e:
        CH.fight(s, DAY, True)
    assert e.value.text == CH.NO_BC and s[CH.KEY]["paid"] == 3
    CH.fight(s, DAY + timedelta(days=1), False)                                 # 换日：次数和价格都重来
    assert (s[CH.KEY]["free"], s[CH.KEY]["paid"]) == (1, 0)


def test_settle_adds_up_the_day_and_guild_only_in_a_guild():
    st = CH.settle(state(free=1), DAY, 1000, False)
    st = CH.settle(st, DAY, 700, True)
    assert (st["damage"], st["best"], st["guild_damage"]) == (1700, 1000, 700)
    st = CH.settle(st, DAY + timedelta(days=1), 5, False)                        # 打到换日之后：算新的一天
    assert (st["damage"], st["best"]) == (5, 5) and st["pending"] == [{"damage": 1700, "guild_damage": 700}]


def test_roll_drops_the_old_implementations_state():
    st = CH.roll({"best": 9, "total": 5, "day": "20261221", "free": 3, "guild_total": 5, "pending": [{"cycle": 1, "total": 5}]}, DAY)
    assert st == state()


def test_reward_waits_for_the_next_day_and_gives_every_tier_reached():
    s = {"challenge": state(free=3, damage=2 * FULL, guild_damage=FULL)}
    assert CH.claim(D, s, DAY) is None
    ints, strs, _ = CH.claim(D, s, DAY + timedelta(days=1))
    both, guild = map(json.loads, strs)
    assert ints == [5000000, 25000] and guild == [[{"id": 255, "count": 1}]] and both == [[{"id": 1113, "count": 100}, {"id": 241, "count": 5}] + guild[0]]
    assert {k: v["a"] for k, v in s["items"].items()} == {"1113": 100, "241": 5, "255": 1}
    assert CH.claim(D, s, DAY + timedelta(days=1)) is None                        # 只能领一次


def test_reward_below_the_first_tier_is_an_empty_report():
    s = {"challenge": state(free=1, damage=10)}
    assert CH.claim(D, s, DAY + timedelta(days=1)) == ([1, 0], ["[]", "[]"], [])


def test_reward_stays_when_the_storage_is_full(monkeypatch):
    monkeypatch.setattr(CH, "bag_fits", lambda *a: False)
    session = {"challenge": state(free=1, damage=FULL)}
    out = call(session, 529, at=NOW + timedelta(days=1))
    assert out == [(C_CHALLENGE, 65535, [CH.BAG_FULL], [])] and session["challenge"]["damage"] == FULL and "items" not in session


def test_sync_replies_with_eight_ints_and_the_rankings():
    session = {"challenge": state(free=1, best=2000, damage=3000, guild_damage=3000), "guild": {"name": "a@b", "uid": "g1"}, "player_name": "P"}
    out = call(session, 272)
    assert out[0] == (C_CHALLENGE, 784, [0, 2000, 2, 0, 300, 50, -18 * 3600, 3], ["2026-12-21"])
    assert [json.loads(x) for x in out[1][3]] == [{"uid": "uid-local-1", "rank": 0, "hs": 2000}] and out[1][1] == 787
    assert [o[1] for o in out[2:]] == [788, 788, 789] and out[2][3] == ["1", ""]
    assert out[3][2] == [0, 2000] and json.loads(out[3][3][0]) == ["[[],[]]"] and json.loads(json.loads(out[3][3][1])[0])["playername"] == "P"
    assert out[4][2:] == ([0, 3], ["a#b@g1@0@"])
    empty = call({}, 272)
    assert empty[1][3] == [] and empty[3][2] == [] and empty[3][3] == ["[]", "[]"] and empty[4][3] == []


def test_fight_starts_the_battle_after_taking_the_try():
    session, battles = {"currencies": {"1": [60, 0]}, "challenge": state(free=3)}, []
    out = call(session, 528, [1], battles=battles)
    assert [o[:2] for o in out] == [(C_CURRENCY, 513), (C_CHALLENGE, 784)] and session["currencies"]["1"][0] == 10
    assert battles[0]["roles"][0] == 1000031
    assert call(session, 528, [1], battles=battles) == [(C_CHALLENGE, 65535, [CH.NO_BC], [])] and len(battles) == 1
    session.update(in_battle=True, challenge=state())
    assert call(session, 528, [0], battles=battles) == [] and session["challenge"]["free"] == 0


def test_claim_sends_items_report_and_sync():
    session = {"challenge": state(free=1, damage=FULL)}
    out = call(session, 529, at=NOW + timedelta(days=1))
    assert [o[0] for o in out] == [C_BACKPACK, C_CHALLENGE, C_CHALLENGE] and out[1][1:3] == (785, [2500000, 0]) and out[2][2][3] == 0
