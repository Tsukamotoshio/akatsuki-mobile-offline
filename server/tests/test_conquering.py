"""試練の道（services / modules conquering）。不依赖游戏数据，表是假的。"""
import json
import os
import random
import sys
import types
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.ids import C_BACKPACK, C_CONQUERING, C_CURRENCY, S_CONQUERING   # noqa: E402
from server.modules import conquering as N                         # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import conquering as CQ                       # noqa: E402
from server.services import rival                                  # noqa: E402
from server.services.battle import effect as E                     # noqa: E402
from server.services.battle import skill as K                      # noqa: E402
from server.services.battle import start as BS                     # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import status as ST                    # noqa: E402
from server.services.team import in_teams                          # noqa: E402
from server.services.role_manage import Failed, disband            # noqa: E402
from server.tests import test_battle_turn as B                     # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit      # noqa: E402

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone(timedelta(hours=9)))
DAY = date(2026, 12, 23)
UIDS = ["role-local-%d" % i for i in range(1, 11)]


def role(rid, rarity=6, group=None, lvs=1):
    return {"_id": rid, "_rarity": rarity, "_craftGroup": rid, "_avatarId": rid, "_nonRegular": False, "_roleGroup": group or rid, "_levelGroup": lvs, "_weapon": 5, "_armor": 6, "_spd": 10.0,
            "_hp": 100.0, "_commonAtk": 1}


TABLES = {
    "role": {**{i: role(i) for i in range(1, 10)}, 10: role(10, rarity=3), 104: role(104, 4, 1, 1), 105: role(105, 6, 1, 2)},
    "level": {1: {"_lvMin": 1, "_lvMax": 30}, 2: {"_lvMin": 30, "_lvMax": 40}},
    "giftbox": {CQ.GIFT: {"_typeData": [1, 2], "_pidData": [16, 8036], "_amountData": [5000, 2]}, CQ.BIG_GIFT: {"_typeData": [2], "_pidData": [8036], "_amountData": [5]}},
    "item": {8036: {"_id": 8036, "_class": 0, "_type": 0, "_storage_stack": 999}},
    "progressive_price": {1: {"_conqueringRefreshPrice": 175}, 2: {"_conqueringRefreshPrice": 200}, 3: {"_conqueringRefreshPrice": -1}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def kit(uid, rid=1, lv=5):
    return {"role": {"id": rid, "uid": uid, "level": lv}, "plate": None, "lines": [], "book": {str(rid): {"crafts": [7, 8]}}}


def fresh():
    st = CQ.roll(None, DAY)
    st["enemies"] = [{"score": 100 + i, "gift_box": CQ.GIFT, "kits": [kit("e%d" % i, 2)]} for i in range(CQ.STAGES)]
    return st


def session(**extra):
    return {"roles_owned": list(range(1, 11)), "currencies": {"1": [1000, 0], "16": [0, 0]}, "items": {}, CQ.KEY: fresh(), **extra}


@pytest.fixture
def game(monkeypatch):
    """(发一条命令, 会话, 开了的战斗)。"""
    monkeypatch.setattr(BS, "kits", lambda design, builder, s, members, crafts, book: [kit(uid, rid) for rid, uid in members])
    s, router, opened = session(), Router(), []
    monkeypatch.setattr(N.BF, "begin", lambda ctx, spec, side: opened.append((spec, side)) or True)
    N.register(router)

    def send(name, *args, texts=(), at=NOW):
        ctx = Ctx(FixedClock(at), s, design=Design())
        return router.dispatch(ctx, Rpc.make(S_CONQUERING, u32=[[N.M.up[name]], list(args)], u64=[[77]], strs=[list(texts)]))
    return send, s, opened


def errno(out):
    return out[-1].u32[1][0]


def form(send):
    return send("TeamEdit", texts=[",".join(UIDS[:5]), ",".join(UIDS[5:7]), ",".join(UIDS[7:9])])


def over(spec, side, won, hp=30):
    """那场战斗打完的样子：我方先发剩 hp。"""
    ours = [S.unit(S.PLAYER, uid, rid, 1, {2: 100, 4: 50, 10: 10}, (0, 0), hp=hp if won != S.ENEMY else 0, cp=40) for rid, uid in side["starters"]]
    bench = [S.unit(S.PLAYER, uid, rid, 1, {2: 100, 4: 50, 10: 10}, (0, 0)) for rid, uid in side["bench"]]
    foe = S.unit(S.ENEMY, "e", 2, 1, {2: 100, 4: 50, 10: 10}, (9, 9), hp=0 if won == S.PLAYER else 9)
    return {**S.create(ours, len(bench), [foe]), "bench": bench, "waves": [spec]}


def test_sync_is_sent_in_pieces_that_join_into_the_whole(game, monkeypatch):
    monkeypatch.setattr("server.core.context.SEGMENT", 400)
    out = game[0]("Sync")
    assert [list(m.u32[1]) for m in out] == [[0, i, len(out)] for i in range(1, len(out) + 1)] and len(out) > 1 and all(m.u64[0][0] == 77 for m in out)
    data = json.loads("".join(m.strs[0][0] for m in out))
    assert data["cur_credit"] == 5 and data["count"] == 0 and len(data["enemy_data"]) == 9 and data["enemy_data"][0] == {"score": 100, "gift_box": CQ.GIFT, "roles": [2], "levels": [5]}
    assert data["team_data"]["1"] == {"id": 1, "credit": 3, "ori_role_uids": [], "cur_role_uids": []} and data["roles_prototype"] == {}


def test_team_rules(game):
    send, s, _ = game
    assert errno(send("TeamEdit", texts=[UIDS[9], "", ""])) == 23                                       # ★3
    assert errno(send("TeamEdit", texts=[UIDS[0], UIDS[0], ""])) == 23                                  # 同一个人进两队
    assert errno(send("TeamEdit", texts=["nobody", "", ""])) == 23
    out = form(send)
    assert errno(out) == 0 and json.loads(out[0].strs[0][0])["team_data"]["1"]["ori_role_uids"] == UIDS[:5]
    assert in_teams(s) == set(UIDS[:9])
    with pytest.raises(Failed):
        disband(Design(), s, [UIDS[0]])


def test_a_sortie_needs_three_teams_and_freezes_them(game):
    send, s, opened = game
    send("TeamEdit", texts=[UIDS[0], UIDS[1], ""])
    assert errno(send("BattleStart", 1, 1)) == 19 and not opened
    form(send)
    assert errno(send("BattleStart", 2, 1)) == 19
    out = send("BattleStart", 1, 1)
    assert list(out[0].u32[1]) == [0, 1] and s[CQ.KEY]["count"] == 1 and set(s[CQ.KEY]["kits"]) == set(UIDS[:9])
    spec, side = opened[0]
    assert (spec["type"], spec["source"], spec["continue"], spec["roles"]) == (5, "conquering", False, [2])
    assert [uid for _, uid in side["starters"]] == UIDS[:4] and [uid for _, uid in side["bench"]] == UIDS[4:5]
    assert errno(form(send)) == 23                                                                      # 编成锁定
    data = json.loads(send("Sync")[0].strs[0][0])
    assert data["roles_prototype"][UIDS[0]]["crafts"] == [7, 8]
    s["in_battle"] = True
    assert errno(send("BattleStart", 1, 1)) == 19


def test_winning_uses_a_try_and_wounds_carry_over(game):
    send, s, opened = game
    form(send)
    send("BattleStart", 1, 1)
    fight = over(*opened[0], S.PLAYER)
    fight["units"][1]["hp"] = 0
    CQ.settle(s[CQ.KEY], fight, S.PLAYER)
    st = s[CQ.KEY]
    assert st["stage"] == 1 and st["left"]["1"] == 2 and st["status"][UIDS[0]] == {"hp": 30, "ep": 50, "cp": 40}
    CQ.settle(st, fight, S.PLAYER)                                                                      # 重复的不再记
    assert st["left"]["1"] == 2
    assert errno(send("BattleStart", 2, 1)) == 19                                                       # 奖励还没领
    assert list(send("Reward", 1)[-1].u32[1]) == [0, 1, CQ.GIFT]
    send("BattleStart", 2, 1)
    _, side = opened[1]
    assert [uid for _, uid in side["starters"]] == [UIDS[0], UIDS[2], UIDS[3], UIDS[4]] and not side["bench"]
    assert side["condition"][UIDS[0]] == {"1": 30, "3": 50, "5": 40}


@pytest.mark.parametrize("won", [None, S.ENEMY])
def test_losing_and_fleeing_keep_the_try_but_not_the_front(game, won):
    send, s, opened = game
    form(send)
    send("BattleStart", 1, 1)
    CQ.settle(s[CQ.KEY], over(*opened[0], won), won)
    assert s[CQ.KEY]["left"]["1"] == 3 and s[CQ.KEY]["stage"] == 0 and CQ.living(s[CQ.KEY], 1) == UIDS[4:5]


def test_reward_is_given_once_in_order(game):
    send, s, _ = game
    s[CQ.KEY]["stage"] = 3
    assert errno(send("Reward", 2)) == 21
    out = send("Reward", 1)
    assert {C_BACKPACK, C_CURRENCY, C_CONQUERING} == {m.index for m in out} and json.loads(out[-1].strs[0][0]) == {"currency": {"16": 5000}, "item": {"8036": 2}, "role": {}}
    assert s["currencies"]["16"] == [5000, 0] and errno(send("Reward", 1)) == 21
    send("Reward", 2)
    assert list(send("Reward", 3)[-1].u32[1]) == [0, 3, CQ.BIG_GIFT] and errno(send("Reward", 4)) == 21


def test_reset_is_free_then_costs_bc(game, monkeypatch):
    send, s, _ = game
    monkeypatch.setattr(CQ, "fill", lambda *a: None)
    form(send)
    st = s[CQ.KEY]
    st.update(stage=2, count=3, reward=1, credit=1, status={UIDS[0]: {"hp": 0, "ep": 0, "cp": 0}}, kits={UIDS[0]: kit(UIDS[0])})
    data = json.loads(send("Restart")[-1].strs[0][0])
    assert (data["stage"], data["reward"], data["count"], data["cur_credit"], data["roles_status"], data["roles_prototype"]) == (0, 0, 0, 0, {}, {})
    assert data["team_data"]["1"]["cur_role_uids"] == UIDS[:5]
    assert errno(send("Restart")) == 22
    assert json.loads(send("BCRestart")[-1].strs[0][0])["bc_refresh_count"] == 1 and s["currencies"]["1"] == [825, 0]
    send("BCRestart")
    refused = send("BCRestart")                                    # 第三次没有价格
    assert s["currencies"]["1"] == [625, 0] and [[list(x) for x in m.u32] for m in refused] == [[[25], [22]], [[8], [255]]]      # 弹提示，再解除「发送中」
    data = json.loads(send("Sync", at=NOW + timedelta(days=2))[0].strs[0][0])
    assert data["cur_credit"] == 2 and data["bc_refresh_count"] == 0


def test_at_most_five_resets_a_day():
    st = fresh()
    for _ in range(5):
        CQ.reset(Design(), {}, st, False)
    st["credit"] = 3
    assert CQ.credit(st) == 0
    with pytest.raises(CQ.Refused):
        CQ.reset(Design(), {}, st, False)
    assert CQ.roll(st, DAY + timedelta(days=1))["credit"] == 4


def test_state_of_the_old_server_is_dropped():
    assert CQ.roll({"day": "2026-12-22", "teams": {"1": ["x"]}, "seed": 3}, DAY)["teams"]["1"] == []


def test_enemies_get_stronger_and_stay_near_the_target(monkeypatch):
    class Sheet:
        def sheet(self, data, plate):
            hp = 100 * data["level"] + 10 * sum(data["equipment_lv"])
            return types.SimpleNamespace(attrs={2: hp, 6: 0, 7: 0, 8: 0, 9: 0, 10: 50})
    own = [{"role": {"id": 105, "uid": "u", "level": 38, "equipment_lv": [10, 10, 0], "orbment": [0, 4, 4, 4, 4, 4, 4], "quartz": [9] * 7}, "plate": None}]
    base = rival.score(Sheet(), own[0])
    foes = CQ.enemies(Design(), Sheet(), types.SimpleNamespace(taught=lambda g: [g]), own, random.Random(5))
    assert [len(e["kits"]) for e in foes] == [4] * 9 and [e["gift_box"] for e in foes] == [CQ.GIFT, CQ.GIFT, CQ.BIG_GIFT] * 3
    assert all(a["score"] < b["score"] for a, b in zip(foes, foes[1:]))
    for power, e in zip(CQ.POWER, foes):
        assert len({TABLES["role"][k["role"]["id"]]["_roleGroup"] for k in e["kits"]}) == 4
        for k in e["kits"]:
            ends = TABLES["level"][TABLES["role"][k["role"]["id"]]["_levelGroup"]].values()
            assert k["role"]["level"] in ends or abs(rival.score(Sheet(), k) - base * power) <= 110
    assert foes[0]["kits"][0]["role"]["quartz"].count(9) == 3 and foes[8]["kits"][0]["role"]["quartz"].count(9) == 7
    assert CQ.enemies(Design(), Sheet(), types.SimpleNamespace(taught=lambda g: [g]), [], random.Random(5))[0]["kits"][0]["role"]["level"] == 1


def test_hardened_battle_has_no_death_no_revival_and_half_the_healing():
    me, down, foe = unit(S.PLAYER, (5, 5)), unit(S.PLAYER, (5, 6), hp=0), unit(S.ENEMY, (6, 5))
    foe["resist"] = {ST.SLEEP: 60}
    fight = {**battle([me, down], [foe]), "bench": []}
    BS.harden(fight, 50, 50)
    me, down, foe = (fight["units"][o] for o in sorted(fight["units"]))
    assert me["resist"][E.DEATH] == foe["resist"][E.DEATH] == 0 and foe["resist"][ST.SLEEP] == 30 and me["resist"][ST.STUN] == 50 and me["resist"][ST.RESIST_GROUPS[200000][0]] == 50
    me["hp"] = 10
    assert S.change(me, hp=21)["hp"] == 10 and S.change(me, hp=-5)["hp"] == -5
    act, _ = turn(fight)
    revive = {**K.load(B.Design(), B.NEAR), "_power": 0, "adds": [{"case": E.REVIVE, "params": (1, 50, 0, 0, 0, 0), "harmful": False}]}
    act._heal(me, down, revive, {})
    assert down["hp"] == 0 and act._reached(me, "team", revive["adds"][0], []) == []


def test_enemies_built_like_heroes_are_sent_as_role_data():
    kits = [kit("e1", 3, 9)]
    info = BS.create([unit(S.PLAYER, (5, 5))], [], [unit(S.ENEMY, (6, 5))], {"_plusCpEnemy": 25, "_plusCpPlayer": 0, "_combatState": 4},
                     {"type": 5, "roles": [3], "uids": ["e1"], "lv": 1, "scene": 1, "group": 1, "kits": kits, "continue": False}, {})["info"]
    assert info["mob_ids"] == [] and info["enemy_roles"] == [{"id": 3, "uid": "e1", "level": 9, "crafts": [7, 8]}] and info["type"] == 5 and not info["continue"]


def test_the_marionette_accessory_does_not_work():
    def skill(sid, case):
        return {"_id": sid, "case": case}
    skills = {1: 1058, 2: 1058, 3: 6}                              # 1、3 装备给的，2 角色自己的
    design = types.SimpleNamespace(table=lambda name: {9: {"_add1": 1, "_add2": 3, "_add3": 0}})
    me, foe = unit(S.PLAYER, (5, 5)), unit(S.ENEMY, (6, 5))
    me["passives"], foe["passives"] = [1, 2, 3], [1]
    fight = {**battle([me], [foe]), "bench": []}
    load, K.load = K.load, lambda d, sid: {"adds": [skill(sid, skills[sid])]}
    try:
        BS.unarm(design, fight)
    finally:
        K.load = load
    assert [u["passives"] for u in fight["units"].values()] == [[2, 3], []]


@pytest.fixture
def conn(monkeypatch):
    """掉线时在試練の道第 2 关里。settled：记过账的关；跑事务的替身直接写回会话。"""
    from server import legacy_bridge as LB
    c, events = LB.LegacyConn.__new__(LB.LegacyConn), Events()
    fight = {**battle([unit(S.PLAYER, (5, 5))], [unit(S.ENEMY, (6, 5))]), "bench": [], "waves": [{"source": "conquering", "kits": [], "stage": 2, "team": 1}]}
    c.state, c.settled = {"in_battle": True, "battle_mobs": {"source": CQ.KEY}, BS.FIGHT: fight}, []
    events.on("battle_over", lambda ctx, booked, battle, how, reward: c.settled.append((booked["stage"], how)))

    def run(fn):
        ctx = Ctx(None, c.state, events=events)
        fn(ctx)
        ctx.commit()
    c.runner = run
    monkeypatch.setattr(LB.LR, "drop", lambda conn: None)
    return c


def test_a_dropped_fight_counts_as_a_retreat(conn):
    from server.services import resume as RS
    conn.state[RS.KEY] = RS.freeze({BS.FIGHT: conn.state[BS.FIGHT]}, [])
    conn._resume_drop(None)
    assert conn.settled == [(2, "fled")]


def test_a_fight_that_cannot_be_resumed_is_settled_and_leaves_nothing(conn, monkeypatch):
    from server import legacy_bridge as LB
    monkeypatch.setattr(LB.LR, "battle_messages", lambda c: 1 / 0)
    assert conn._resume_battle() == [] and conn.settled == [(2, "fled")] and not any(conn.state.values())


def test_the_result_is_booked_at_once_and_the_client_hears_after_the_result_screen(game):
    send, s, opened = game
    form(send)
    send("BattleStart", 1, 1)
    events, (spec, side) = Events(), opened[-1]
    N.subscribe(events)
    ctx = Ctx(FixedClock(NOW), s, design=Design(), events=events)
    ctx.emit("battle_over", booked=spec, battle=over(spec, side, S.PLAYER), how="won", reward={})
    assert not ctx.out and ctx.state(CQ.KEY)["stage"] == 1
    ctx.emit("battle_closed", booked=spec, result={})
    assert ctx.out[0].u32 == ((N.D["BattleEnd"],), (0, 1)) and ctx.out[1].u32[0] == (N.D["Sync"],)


def test_a_request_without_its_arguments_is_answered(game):
    assert errno(game[0]("BattleStart", 1)) != 0 and errno(game[0]("Reward")) != 0
