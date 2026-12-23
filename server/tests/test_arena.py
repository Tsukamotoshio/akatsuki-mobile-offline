"""武術大会（services / modules arena）。不依赖游戏数据，表是假的。"""
import json
import os
import random
import sys
from types import SimpleNamespace
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_ARENA, C_BACKPACK, C_ENERGY, C_MAIL, C_MONSTER_BOOK, S_ARENA   # noqa: E402
from server.modules import arena as N                              # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import arena as AR                            # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.mail import MAILBOX_CAP                       # noqa: E402
from server.services.role_data import in_teams                     # noqa: E402

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone(timedelta(hours=9)))              # 周三，这一周从 12-17 起
DAY = date(2026, 12, 23)
UIDS = ["role-local-%d" % i for i in range(1, 6)]
TABLES = {
    "role": {i: {"_id": i, "_rarity": 5, "_craftGroup": i, "_avatarId": i, "_nonRegular": False, "_roleGroup": i, "_levelGroup": 1, "_weapon": 5, "_armor": 6} for i in range(1, 21)},
    "level": {1: {"_lvMin": 1, "_lvMax": 30}},
    "item": {AR.TICKET: {"_id": AR.TICKET, "_class": 0, "_type": 0, "_storage_stack": 999}},
    "progressive_price": {1: {"MarketRefreshPrice": 10}, 2: {"MarketRefreshPrice": 20}, 3: {"MarketRefreshPrice": 0}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def kit(uid, rid):
    return {"role": {"id": rid, "uid": uid, "level": 5}, "plate": None, "lines": [], "book": {str(rid): {"crafts": [7]}}}


@pytest.fixture
def game(monkeypatch):
    """(send, 存档, 开战过的 [(spec, side)])。每个角色的战斗评价都是 100。"""
    monkeypatch.setattr(AR, "instances", lambda s: [(i, uid, i) for i, uid in enumerate(UIDS, 1)])
    monkeypatch.setattr(N.BS, "kits", lambda design, builder, session, members, crafts, book: [kit(uid, rid) for rid, uid in members])
    monkeypatch.setattr(N.BS, "role_data", lambda k: {**k["role"], "crafts": [7]})
    monkeypatch.setattr(N, "Heroes", lambda design: None)
    monkeypatch.setattr(N, "Crafts", lambda design: None)
    monkeypatch.setattr(N.rival, "score", lambda sheet, k: 100)
    monkeypatch.setattr(N.rival, "team", lambda design, sheet, crafts, known, own, power, cap, prefix, rng, size=4: [(int(100 * power), kit("%s-%d" % (prefix, i), i)) for i in range(1, 5)])
    energy = {"left": 1}
    monkeypatch.setattr(N.EN, "Rules", lambda design: None)
    monkeypatch.setattr(N.EN, "get", lambda s, rules, t, now: energy["left"])
    monkeypatch.setattr(N.EN, "spend", lambda s, rules, t, n, now: (energy.update(left=energy["left"] - n) or energy["left"], ["{}"]))
    s, opened, router = {"player_name": "リィン", "player_lv": 30, "currencies": {"1": [25, 0]}, "items": {}}, [], Router()
    N.register(router)

    def send(name, ints=(), texts=(), mode=0, at=NOW):
        ctx = Ctx(FixedClock(at), s, design=Design(), legacy={"craft_data": dict, "kit_battle": lambda spec, side: opened.append((spec, side)) or AR.charge(Design(), s, state(s, spec["mode"]), spec) and []})
        return router.dispatch(ctx, Rpc.make(S_ARENA, u32=[[N.M.up[name]], [mode]], s32=[list(ints)], strs=[list(texts)]))
    return send, s, opened


def refused(out):
    """没弹文本的拒绝：只回一次现在的对手。"""
    return names(out) == ["sync_enemy_reply"]


def names(out):
    reply = {v: k for k, v in N.D.items()}
    return [reply[m.u32[0][0]] for m in out if m.index == C_ARENA]


def enter(send, mode=0):
    send("set_arena_team", [0], UIDS[:4], mode)
    return send("season_start", mode=mode)


def state(s, mode=0):
    return s[AR.KEY]["modes"][str(mode)]


def finish(s, opened, won, at=DAY):
    spec, _ = opened[-1]
    return AR.settle(AR.roll(s, spec["mode"], at), spec, won)


def test_sync_has_all_the_fields_the_client_reads_and_zero_score_before_joining(game):
    send, s, _ = game
    s[AR.KEY] = {"season": 1, "team": ["x"]}                                                            # 旧实现的格式
    out = send("sync")
    assert names(out) == ["sync_reply", "sync_enemy_reply"]
    assert len(out[0].s32[0]) == 7 and out[0].s32[0][1] == 0 and len(out[0].strs[0]) == 7 and out[0].u32[1] == (0,)
    out = enter(send)
    assert names(out) == ["sync_reply", "sync_teams_reply", "sync_enemy_reply"]
    assert out[0].s32[0][1] == AR.BASE and len(out[2].strs[0]) == 5 and set(json.loads(out[1].strs[0][0])["ateams"]) == {"1", "2", "3", "4"}
    assert refused(send("season_start")) and in_teams(s) == set(UIDS[:4])


def test_team_needs_different_allowed_roles(game):
    send, s, _ = game
    assert refused(send("set_arena_team", [0], [UIDS[0], UIDS[0]])) and refused(send("set_arena_team", [0], ["nobody"])) and refused(send("set_arena_team", [0], UIDS))
    _, banned = AR.special({(i, i): [i] for i in range(1, 21)}, {"week": "2026-12-17"}, AR.BAN)
    own = [uid for i, uid in enumerate(UIDS, 1) if i in banned]
    assert len(banned) == AR.BAN_ROLES and all(refused(send("set_arena_team", [0], [uid], mode=1)) for uid in own)
    enter(send)
    send("set_arena_team", [0], UIDS[:3])
    out = send("fight_apply", [0], ["foe-1-0"])
    assert names(out) == ["send_note"] and out[0].s32[0] == (AR.NOT_READY,)


def test_a_win_scores_more_against_stronger_foes_and_sweeping_adds_fifty(game):
    send, s, opened = game
    enter(send)
    gained = []
    for foe in list(state(s)["foes"]):
        assert names(send("fight_apply", [0], [foe["uid"]])) == ["vs_begin_reply"] and state(s)["pending"]
        assert send("fight_begin") == []
        spec, side = opened[-1]
        assert (spec["type"], spec["continue"], spec["unarm"]) == (AR.BATTLE_TYPE, False, True) and spec["group"] in AR.MOB_GROUPS[0] and [uid for _, uid in side["starters"]] == UIDS[:4]
        done = finish(s, opened, S.PLAYER)
        gained.append(done["add"])
    assert gained == [25 + 12, 25 + 5, 25, 25, 25] and done["sweep"] == 50 and state(s)["score"] == AR.BASE + sum(gained) + 50
    assert [m[0][0] for m in N.result_messages(0, done)] == [[N.D[k]] for k in ("battle_end", "vs_end", "arena_bonus")]
    assert state(s)["used"] == 5 and len(state(s)["records"]) == 5
    assert refused(send("fight_apply", [0], [foe["uid"]]))                                                 # 赢过的不能再打
    old = state(s)["serial"]
    assert names(send("refresh_enemy")) == ["sync_enemy_reply"] and state(s)["serial"] == old + 1       # 全赢了换一批不花次数


@pytest.mark.parametrize("won", [None, S.ENEMY])
def test_losing_three_times_closes_a_foe(game, won):
    send, s, opened = game
    enter(send)
    for _ in range(3):
        send("fight_apply", [0], ["foe-1-0"])
        send("fight_begin")
        assert finish(s, opened, won)["add"] == 0
    assert refused(send("fight_apply", [0], ["foe-1-0"])) and state(s)["score"] == AR.BASE and (state(s)["lost"], len(state(s)["records"])) == (3, 1)


def test_after_five_fights_it_costs_bc_until_the_price_list_ends(game):
    send, s, opened = game
    enter(send)
    state(s)["used"] = 5
    out = send("fight_apply", [0], ["foe-1-0"])
    assert names(out) == ["arena_energy_less"] and out[0].s32[0] == (10, 0, 2)
    assert refused(send("fight_begin")) and not opened                                                  # 还没确认花 BC
    assert names(send("fight_apply", [1], ["foe-1-0"])) == ["vs_begin_reply"] and s["currencies"]["1"] == [25, 0]
    assert send("fight_begin") == [] and s["currencies"]["1"] == [15, 0] and len(opened) == 1
    out = send("fight_apply", [1], ["foe-1-1"])
    assert names(out) == ["send_note"] and out[0].s32[0] == (AR.NO_BC,)                                 # 20 BC 不够
    state(s)["used"] = 7
    assert names(send("fight_apply", [1], ["foe-1-1"])) == ["arena_energy_no_more"]
    assert refused(send("fight_begin")) and len(opened) == 1                                               # 没点挑战就来的
    send("sync", at=NOW + timedelta(hours=18, minutes=1) - timedelta(days=1))
    assert state(s)["used"] == 7                                                                        # 06:00 才换日
    assert names(send("fight_apply", [0], ["foe-1-1"], at=NOW + timedelta(hours=17))) == ["arena_energy_no_more"]


def test_refresh_uses_a_try_then_a_ticket(game):
    send, s, _ = game
    enter(send)
    assert [m.index for m in send("refresh_enemy")] == [C_ENERGY, C_ARENA]
    assert names(send("refresh_enemy")) == ["send_note"]
    N.B.grant(s, N.B.Rules(Design()), AR.TICKET, 1, False)
    assert [m.index for m in send("refresh_enemy")] == [C_BACKPACK, C_ARENA] and not N.B.count(s, AR.TICKET)


def test_practice_from_the_records_changes_nothing(game):
    send, s, opened = game
    enter(send)
    send("fight_apply", [0], ["foe-1-0"])
    send("fight_begin")
    finish(s, opened, S.ENEMY)
    before = {k: v for k, v in state(s).items() if k != "serial"}
    assert len(send("fight_record")[0].strs[0]) == 1
    assert names(send("sim_fight_apply", [0], ["foe-1-0"])) == ["vs_begin_reply"]
    send("fight_begin")
    assert not opened[-1][0]["fight"] and finish(s, opened, S.PLAYER)["add"] == 0 and {k: v for k, v in state(s).items() if k != "serial"} == before


def test_a_new_week_mails_the_reward_and_starts_over(game):
    send, s, opened = game
    enter(send)
    send("fight_apply", [0], ["foe-1-0"])
    send("fight_begin")
    state(s)["won"] = 30
    s["mails"] = [{"read": True}] * MAILBOX_CAP
    out = send("sync", at=NOW + timedelta(days=1))                                                      # 周四
    place = AR.rank(AR.BASE, 1) + 1
    assert out[0].s32[0][1:5] == (0, AR.PLAYERS + 1, place - 1, AR.BASE) and state(s)["team"] == UIDS[:4]
    assert len(state(s)["owed"]) == 1 and finish(s, opened, S.PLAYER, DAY + timedelta(days=1))["add"] == 0 == state(s)["won"]  # 上一周开的那一场不算
    s["mails"] = []
    assert send("sync", at=NOW + timedelta(days=1))[-1].index == C_MAIL
    assert s["mails"][0]["items"]["19996"] == 6 and not state(s)["owed"] and send("sync", at=NOW + timedelta(days=1))[-1].index == C_ARENA


def test_a_challenge_across_the_week_change_is_played_for_nothing(game):
    send, s, opened = game
    enter(send)
    send("fight_apply", [0], ["foe-1-0"])
    assert names(send("fight_begin", at=NOW + timedelta(days=1))) == [] and not opened[-1][0]["fight"] and state(s)["used"] == 0
    assert finish(s, opened, S.PLAYER, DAY + timedelta(days=1))["add"] == 0


def test_a_fight_is_scored_once(game):
    send, s, opened = game
    enter(send)
    send("fight_apply", [0], ["foe-1-0"])
    send("fight_begin")
    assert finish(s, opened, S.PLAYER)["add"] and finish(s, opened, S.PLAYER)["add"] == 0 and state(s)["won"] == 1


def test_rank_falls_during_the_week_and_the_board_holds_the_player_once(game):
    assert AR.rank(AR.BASE + 300, 1 / 7) < AR.rank(AR.BASE + 300, 1) and AR.rank(10 ** 6, 1) == 0
    send, s, _ = game
    enter(send)
    place = send("sync")[0].s32[0][0]
    for low in (0, place - 10):
        out = send("ranking_board", [low, low + 49])[0]
        rows = list(zip(out.s32[0][::2], out.s32[0][1::2]))
        assert [r for r, _ in rows] == list(range(low, min(low + 50, AR.PLAYERS + 1))) and [n for _, n in rows] == sorted((n for _, n in rows), reverse=True)
        assert sum(json.loads(x)["uid"] == "me" for x in out.strs[0]) == (low > 0)
    assert not any(json.loads(x)["uid"] == "me" for x in send("ranking_board", [7950, 8000], mode=1)[0].strs[0])       # 没参加的不在榜上
    who = json.loads(out.strs[0][0])["uid"]
    for uid in (who, "me", "foe-1-0"):
        assert len(json.loads(send("query_team", [], [uid])[0].strs[0][0])) == 4
    assert refused(send("query_team", [], ["npc-0"]))


def test_rewards_follow_the_table():
    assert AR.rewards(0, 1, 105) == {385: 1, 1123: 600, 1130: 600, 1125: 40, 19998: 6}
    assert AR.rewards(1, 8000, 0) == {200000614: 1, 1121: 10, 1128: 10, 1125: 2} and AR.rewards(0, 8001, 9) == {19995: 3}
    pages = AR.reward_blocks(0)
    assert len(pages) == 4 and len(pages[0]) == 12 and len(pages[3]) == 7


def test_draw_keeps_the_order_of_strength(game):
    send, s, _ = game
    enter(send)
    AR.draw(Design(), None, None, {(i, i): [i] for i in range(1, 21)}, state(s), 0, DAY, [(100, {"id": 1})], random.Random(1))
    foes = state(s)["foes"]
    assert [f["index"] for f in foes] == sorted(f["index"] for f in foes) and [f["tbp"] for f in foes] == sorted((f["tbp"] for f in foes), reverse=True)


def test_bridge_settles_and_ends_the_fight(monkeypatch, game):
    from server import legacy_bridge as LB
    import battlestats
    import energy
    send, s, opened = game
    enter(send)
    send("fight_apply", [0], ["foe-1-0"])
    send("fight_begin")
    pushed, given = [], []
    c = LB.LegacyConn.__new__(LB.LegacyConn)
    c.state = s
    c.push = lambda index, **buckets: pushed.append((index, buckets["uint32"][0][0]))
    c._achv = lambda *calls: given.append(calls)
    monkeypatch.setattr(energy, "get", lambda conn, t: 7)
    monkeypatch.setattr(energy, "set_energy", lambda conn, t, v: given.append(v))
    monkeypatch.setattr("server.core.clock.SystemClock.now", lambda self: NOW)
    spec = opened[-1][0]
    c._arena_settle(spec, S.PLAYER, DAY)
    assert given[0] == 8 and battlestats.stats(c)["arena_wins"] == 1 and s["combat_stats"]["arena_rank"] == AR.rank(state(s)["score"], 1) + 1
    assert pushed.pop(0)[0] == C_MONSTER_BOOK
    c._kit_end(AR.KEY)
    assert pushed == [(C_ARENA, N.D["battle_end"]), (C_ARENA, N.D["vs_end"])]


@pytest.mark.parametrize("opens", [True, False])
def test_only_a_fight_that_opened_is_charged(monkeypatch, game, opens):
    from server import legacy_bridge as LB
    import quests as Q
    send, s, opened = game
    enter(send)
    state(s)["used"] = 5
    send("fight_apply", [1], ["foe-1-0"])
    monkeypatch.setattr(AR, "charge", lambda *a: [])                                                    # 夹具自己扣的那次不算
    send("fight_begin")
    monkeypatch.undo()
    pushed = []
    c = LB.LegacyConn.__new__(LB.LegacyConn)
    c.state, c.design = s, Design()
    c.push = lambda index, **buckets: pushed.append((index, buckets["uint32"][0][0]))
    monkeypatch.setitem(sys.modules, "battlestats", SimpleNamespace(battle_start=lambda conn: None))
    c.opener = (lambda spec, side: True) if opens else (lambda spec, side: 1 / 0)
    monkeypatch.setattr(Q, "persist", lambda conn: None)
    monkeypatch.setattr(N.BS, "role_data", lambda k: k["role"])
    c._kit_battle(*opened[-1])
    if opens:
        assert (s["currencies"]["1"], state(s)["used"], c.snapshot, len(pushed)) == ([15, 0], 6, True, 1)
    else:
        assert (s["currencies"]["1"], state(s)["used"]) == ([25, 0], 5) and pushed == [(C_ARENA, N.D["battle_end"]), (C_ARENA, N.D["vs_end"])]
        assert "battle_mobs" not in s
