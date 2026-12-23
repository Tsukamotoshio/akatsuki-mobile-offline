"""战斗开始前和分出胜负之后（server/legacy_battle.py）：各种来源的收尾。旧模块都是替身，不依赖游戏数据。"""
import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import legacy_battle as FIN                            # noqa: E402
from server.ids import C_BATTLE, C_CHALLENGE, C_DUNGEON, C_EXPLORATION              # noqa: E402
from server.services import challenge as CH                        # noqa: E402
from server.services.battle import start as BS                     # noqa: E402
from server.services.battle import state as S                      # noqa: E402

NOTHING = {"items": {}, "sepiths": {}, "exps": {}, "death": 0}


def unit(order, side, hp, **extra):
    return {"order": order, "side": side, "uid": "u%d" % order, "role": order, "hp": hp, "ep": 5, "cp": 70, "pos": [order, 0], "size": 0, **extra}


def fight(ours=(30, 0), foes=(0, 0), **extra):
    """两个先发、一个替补。"""
    units = [unit(i, S.PLAYER, hp) for i, hp in enumerate(ours)] + [unit(len(ours) + i, S.ENEMY, hp, full=100) for i, hp in enumerate(foes)]
    return {"units": {u["order"]: u for u in units}, "bench": [unit(9, S.PLAYER, 9)], "turns": 6, **extra}


class Conn:
    quitting = False

    def __init__(self, **state):
        self.state, self.pushed, self.told, self.opened, self.opens = state, [], [], [], True
        self.design = SimpleNamespace(row=lambda table, rid: None, table=lambda name: {})

    def push(self, index, uint32=None, sint32=None, strings=None, **_):
        if not self.quitting:
            self.pushed.append((index, (uint32 or sint32)[0][0], ((uint32 or sint32)[1:] or [[]])[0], strings[0]))

    def story(self, ask, *args):
        self.told.append((ask, *args))

    def story_later(self):
        self.told.append("later")

    def opener(self, spec, side):
        self.opened.append((spec, side))
        return self.opens

    def team_members(self, run=None):
        self.run = run
        return [[(11, "u0"), (12, "u1")], [(13, "u9")]]

    def _kit_settle(self, battle):
        self.told.append("settle")

    def _kit_end(self, source):
        self.told.append(("end", source))


@pytest.fixture(autouse=True)
def old(monkeypatch):
    """旧模块的替身。done：完成了的任务；log：调了什么。"""
    log, done = [], set()
    note = lambda name: lambda conn, *args, **kw: log.append((name, *args))
    fakes = {"battlestats": dict(battle_start=note("start"), battle_win=note("win")),
             "quests": dict(persist=note("persist"), done=lambda conn, q: q in done, start=note("accept"), complete=lambda conn, q, run_reward: (done.add(q), log.append(("complete", q, run_reward)))),
             "handlers": dict(push_role_sync=note("roles"), push_level_sync=note("levels")),
             "leveling": dict(push_update=note("level"), add_xp=note("xp")),
             "achv": dict(grant=note("stars"), _period=lambda conn, kind: conn.state.setdefault(kind, {"counts": {}}), sync_progress=note("sync"), bump=note("bump"), _team_power=lambda conn: 9),
             "rewards": dict(grant_result=lambda conn, res, tag="": log.append(("gift", res["currency"]))),
             "items": dict(grant=note("item")), "currency": dict(grant=note("money")),
             "training": dict(extend_reward_json=lambda conn, out: out["items"].update({7: 1}), after_battle=note("training"))}
    for name, fake in fakes.items():
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(**fake))
    timers = []
    monkeypatch.setattr(FIN, "_later", lambda seconds, fn, *args: timers.append((seconds, fn, args)))
    monkeypatch.setattr(FIN, "battle_reward", lambda conn, battle: conn.state[FIN.RESULT].update(levels=1) or {**NOTHING, "items": {}, "sepiths": {"32": 1}})
    return SimpleNamespace(log=log, done=done, timers=timers, run=lambda: [fn(*args) for _, fn, args in timers])


def names(old):
    return [entry[0] for entry in old.log]


# ---- 开战 ----
def test_a_battle_opens_with_the_main_team_and_what_the_last_one_left(old):
    left = {"u0": {"1": 30}}
    conn = Conn(dungeon_instance=1, deploy_slots=[1, 2], battle_condition=left, battle_result={"how": "won"}, fight={"lost": True})
    spec, later = {"source": "dungeon", "roles": [1], "uids": ["a"], "hps": [1], "cls": 0}, {"roles": [2], "uids": ["b"], "hps": [1], "cls": 2}
    assert FIN.begin(conn, {**spec, "next": [later]})
    [(_, side)] = conn.opened
    assert side == {"condition": left, "starters": [(11, "u0"), (12, "u1")], "bench": [(13, "u9")], "slots": [1, 2]}
    assert conn.state["in_battle"] and conn.state["battle_mobs"]["roles"] == [1, 2] and not {FIN.RESULT, BS.FIGHT} & set(conn.state) and names(old) == ["start"]
    conn = Conn(battle_condition=left)                             # 不在地城里：上一场剩的不带过来
    own = {"starters": [(1, "x")], "bench": [], "slots": [3, 3]}
    FIN.begin(conn, spec, own)
    assert conn.opened[0][1] == {"condition": {}, **own} and FIN.CONDITION not in conn.state


@pytest.mark.parametrize("broken", [False, True])
def test_a_battle_that_does_not_open_leaves_nothing(old, broken):
    conn = Conn()
    conn.opens = False
    if broken:
        conn.opener = None
    assert not FIN.begin(conn, {"source": "training"}) and conn.state == {} and not old.log


def test_the_same_enemy_is_not_fought_twice(old):
    conn = Conn(dungeon_instance=1, dungeon_floor_name="f1", dungeon_mob_done={"f1": ["5"], "f2": ["6"]})
    assert not FIN.open_dungeon(conn, 5, {}) and conn.pushed == [(C_DUNGEON, 514, [], ["[[5,1,1,0]]"])] and not conn.opened
    assert FIN.open_dungeon(conn, 6, {"source": "dungeon"}) and conn.state["battle_mobs"]["mob"] == 6
    assert not FIN.open_dungeon(conn, 7, {}) and len(conn.opened) == 1                         # 正在打


def test_a_story_battle_needs_a_lineup(monkeypatch):
    monkeypatch.setattr(FIN.DB, "rules", lambda path: {"60007": {"enemies": [[5, 2]], "lv": 9, "hp": 30}})
    conn, role = Conn(), {"_spd": 1, "_hp": 2, "_commonAtk": 6}
    conn.design = SimpleNamespace(row=lambda table, rid: role if table == "role" else {"_deployment": 2, "_aBattleMobGroup": 1619, "_aBattleScene": 202})
    FIN.open_story(conn, 200001)
    assert not conn.opened and not conn.state
    FIN.open_story(conn, 60007)
    FIN.open_story(conn, 60007)                                    # 已经开了
    [(spec, _)] = conn.opened
    assert (spec["roles"], spec["lv"], spec["group"], spec["scene"], spec["trigger_id"], spec["source"], spec["hp"]) == ([5, 5], 9, 1619, 202, 60007, "story", 30)


# ---- 分出胜负、点完结算 ----
def test_a_dungeon_win_keeps_the_condition_and_removes_the_enemy(old):
    conn = Conn(dungeon_instance=1, dungeon_floor_name="f1", in_battle=True, battle_mobs={"source": "dungeon", "mob": 5, "roles": [3, 3]})
    won, reward, _ = FIN.over(conn, fight(ko=True))
    assert won == "true" and json.loads(reward)["sepiths"] == {"32": 1} and ("killed", {3: 2}) in conn.told and names(old) == ["win", "persist"]
    assert conn.state[FIN.CONDITION] == {"u0": {"1": 30, "3": 5, "5": 70}, "u1": {"1": 1, "3": 5, "5": 70}, "u9": {"1": 9, "3": 5, "5": 70}}
    assert conn.state["dungeon_ko"] == 1 and conn.state["dungeon_mob_done"] == {"f1": ["5"]} and "in_battle" not in conn.state and not conn.pushed
    conn.state["player_level_push_pending"] = True
    FIN.closed(conn)
    assert [p[:2] for p in conn.pushed] == [(C_BATTLE, 209)] and not {"battle_mobs", FIN.RESULT} & set(conn.state) and conn.told[-1] == "later"
    assert [t[0] for t in old.timers] == [FIN.BACK, FIN.LEVELS]
    old.run()
    assert conn.pushed[1:] == [(C_DUNGEON, 514, [], ["[[5,1,1,0]]"])] and names(old)[2:] == ["level", "roles", "levels"]
    FIN.closed(conn)                                               # 重复的只应答
    assert len(conn.pushed) == 3 and len(old.timers) == 2


def test_losing_heals_the_team_and_a_retreat_does_not(old):
    for foes, ours, how in (((9, 9), (0, 0), "lost"), ((9, 9), (30, 20), "fled")):
        conn = Conn(dungeon_instance=1, battle_mobs={"source": "dungeon", "mob": 5, "roles": [3]}, battle_condition={"u0": {"1": 40}}, fight={"lost": True})
        assert FIN.over(conn, fight(ours, foes))[:2] == ["false", json.dumps(NOTHING, separators=(",", ":"))] and conn.state[FIN.RESULT]["how"] == how
        old.timers.clear()
        FIN.closed(conn)
        assert ("dungeon_mob_done" in conn.state, BS.FIGHT in conn.state) == (False, False)
        assert (FIN.CONDITION in conn.state, [t[0] for t in old.timers]) == ((False, [FIN.HEAL]) if how == "lost" else (True, []))
    conn.state["in_battle"] = True
    FIN._push_roles(conn, False)                                   # 已经又开了一场
    assert "roles" not in names(old)


def test_a_failing_reward_still_ends_the_battle(old, monkeypatch):
    monkeypatch.setattr(FIN, "battle_reward", lambda conn, battle: 1 / 0)
    conn = Conn(battle_mobs={"source": "training", "trigger_id": 70})
    assert json.loads(FIN.over(conn, fight())[1]) == {**NOTHING, "items": {"7": 1}} and ("training", 70) in old.log
    assert NOTHING["items"] == {} == FIN.NOTHING["items"]


def test_story_goes_on_after_a_win(old):
    for trigger, dungeon, wait in ((60102, {}, FIN.BACK), (60004, {}, FIN.STORY_PROLOGUE), (60101, {"dungeon_instance": 1}, FIN.STORY_IN_DUNGEON)):
        conn = Conn(battle_mobs={"source": "story", "trigger_id": trigger}, **dungeon)
        FIN.over(conn, fight())
        old.timers.clear()
        FIN.closed(conn)
        assert old.timers[0][0] == wait and conn.state["story_battle_clearing"] == trigger
        assert old.timers[0][2] == (conn,)                         # 定时器按它更新续玩的快照
        old.timers[0][1](conn)
        assert conn.told[-1] == ("won", trigger) and "story_battle_clearing" not in conn.state


def test_losing_in_the_prologue_goes_back_to_the_city(old):
    def lose(**state):
        conn = Conn(battle_mobs={"source": "story", "trigger_id": 60004}, **state)
        FIN.over(conn, fight((0, 0), (5,)))
        old.timers.clear()
        FIN.closed(conn)
        old.run()
        return [p for p in conn.pushed if p[0] == C_EXPLORATION]
    assert lose() == [(C_EXPLORATION, 5, [101, 101], [])] and lose(last_city=201) == [(C_EXPLORATION, 5, [201, 100], [])]
    assert lose(dungeon_instance=1) == []
    old.done.add("101")
    assert lose() == []


def test_a_tower_floor_gives_its_first_clear_gift_once(old, monkeypatch):
    row = {"_id": 1, "_quest": 601}
    monkeypatch.setattr(FIN, "ET", SimpleNamespace(by_trigger=lambda design, t: row if t == 2001 else None, clear_gift=lambda *a: {"currency": {16: 1100}, "items": {300011: 1}}, clear_exp=lambda row: 50,
                                                   first_clear_gift=lambda *a: 901, stars=lambda row: [71, 72], clear_achievement=lambda *a: 0))
    monkeypatch.setattr(FIN, "_rewards", lambda design: SimpleNamespace(resolve=lambda gift, force: {"currency": {16: 150}}))
    conn = Conn()
    for again in (False, True):
        old.log.clear()
        conn.state["battle_mobs"] = {"source": "tower", "trigger_id": 2001}
        assert json.loads(FIN.over(conn, fight())[1])["items"] == {"300011": 1} and conn.state["player_level_push_pending"]
        first = [] if again else [("accept", 601), ("complete", 601, False), ("gift", {16: 150})]
        assert [e for e in old.log if e[0] not in ("win", "persist")] == [("gift", {16: 1100}), ("xp", 50), *first, ("stars", [71, 72])]
    old.log.clear()
    FIN.over(conn, fight((0, 0), (5,)))
    assert names(old) == ["persist"]


def test_a_raid_records_the_damage_whoever_wins(old, monkeypatch):
    monkeypatch.setattr(CH, "fight_reward", lambda design: [(8056, 1), (261, 2)])
    conn = Conn(battle_mobs={"source": "raid"})
    FIN.over(conn, fight((30, 0), (30, 90)))
    FIN.closed(conn)
    assert conn.state["challenge"]["damage"] == 80 and [e for e in old.log if e[0] == "item"] == [("item", 8056, 1), ("item", 261, 2)]
    assert [p[1] for p in conn.pushed] == [209, 784, 786] and json.loads(conn.pushed[2][3][0]) == [{"id": 8056, "count": 1}, {"id": 261, "count": 2}]
    assert conn.state["day"]["counts"] == {"d_raid": 1, "d_raid_damage": 80} and conn.state["week"]["counts"] == {"w_raid": 1, "w_raid_damage": 80}
    assert conn.state["raid_all"] == {"total": 80, "battles": 1, "best": 80} and "bump" not in names(old)


def test_a_raid_in_a_guild_reports_only_what_was_granted(old, monkeypatch):
    monkeypatch.setattr(CH, "fight_reward", lambda design: [(8056, 1), (261, 2)])
    monkeypatch.setattr(FIN.G, "member_rpcs", lambda state, now, power: [(562, [[1]], [["名单"]])])
    monkeypatch.setattr(sys.modules["items"], "grant", lambda conn, iid, n: 1 / 0 if iid == 261 else None)
    conn = Conn(guild={"uid": "g"}, battle_mobs={"source": "raid"})
    FIN.over(conn, fight((30, 0), (100, 100)))
    FIN.closed(conn)
    assert ("money", FIN.G.POINTS, FIN.G.RAID_POINTS) in old.log and ("bump", "cum_raid_zero") in old.log
    assert [p[0] for p in conn.pushed] == [C_BATTLE, 562, C_CHALLENGE, C_CHALLENGE] and json.loads(conn.pushed[3][3][0]) == [{"id": 8056, "count": 1}]


@pytest.mark.parametrize("source", FIN.KITS)
def test_fights_without_a_reward_screen_settle_at_once(old, source):
    conn = Conn(battle_mobs={"source": source})
    assert FIN.over(conn, fight())[1] == "null" and conn.told[0] == "settle"
    FIN.closed(conn)
    assert ("end", source) in conn.told


def test_force_quit_finishes_whatever_was_left(old):
    conn = Conn(dungeon_instance=1, in_battle=True, battle_mobs={"source": "dungeon", "mob": 5})
    FIN.force_quit(conn, fight((30, 0), (5,)))                     # 还在打的算输，连同之前的血量
    assert conn.quitting and not conn.pushed and not {"in_battle", "battle_mobs", FIN.RESULT, FIN.CONDITION} & set(conn.state)
    conn = Conn(battle_mobs={"source": "raid"}, battle_result={"how": "won", "damage": 7})
    FIN.force_quit(conn, None)                                     # 赢了停在结算的
    assert conn.state["challenge"]["damage"] == 7
    conn = Conn()
    FIN.force_quit(conn, None)
    assert conn.state == {}


# ---- 桥 ----
def bridge(monkeypatch, state):
    from server import legacy_bridge as LB
    conn = LB.LegacyConn.__new__(LB.LegacyConn)
    conn.state = state
    return LB, conn


def test_a_battle_that_cannot_be_resumed_leaves_nothing(monkeypatch):
    """换成重写的战斗之前存下的续玩数据，没有 FIGHT。"""
    LB, conn = bridge(monkeypatch, {"in_battle": True, "battle_mobs": {"roles": [1]}, "keep": 1})
    monkeypatch.setattr(LB.LR, "drop", lambda c: None)
    assert conn._resume_battle() == [] and conn.state == {"keep": 1}


def test_a_paid_continue_is_saved_at_once(monkeypatch):
    LB, conn = bridge(monkeypatch, {"battle_mobs": {}, FIN.RESULT: {"how": "lost"}, "fight": {"again": 2, "units": {}}})
    conn._battle_again()
    assert conn.state["in_battle"] and FIN.RESULT not in conn.state and conn.snapshot
    saves, conn.resuming = [], False
    monkeypatch.setattr(LB.LR, "persist", lambda c, frozen: saves.append(frozen["battle"] and frozen["state"]["fight"]))
    monkeypatch.setattr(LB.LR, "saved_keys", lambda: ())
    LB.LR.after(conn)
    LB.LR.after(conn)
    assert saves == [repr(conn.state["fight"])] and not conn.snapshot


def test_the_team_is_the_one_rearranged_in_the_dungeon(monkeypatch):
    _, conn = bridge(monkeypatch, {"roles_owned": [1, 2, 3]})
    uids = [uid for _, uid, _ in __import__("server.services.role_data", fromlist=["x"]).instances(conn.state)]
    monkeypatch.setitem(sys.modules, "player_data", SimpleNamespace(team_order_json=lambda c: json.dumps([[uids[0], "gone", None, None], [uids[1], None, None, None]])))
    assert conn.team_members() == [[(1, uids[0])], [(2, uids[1])]]
    conn.state["dungeon_run"] = {"team": [uids[1], uids[0]]}
    assert conn.team_members(conn.state["dungeon_run"]) == [[(2, uids[1]), (1, uids[0])], []] and conn.team_members() == [[(1, uids[0])], [(2, uids[1])]]


def test_a_cleared_run_no_longer_decides_the_team():
    conn = Conn(dungeon_run={"team": ["a"]})
    FIN.main_side(conn)
    assert conn.run == {"team": ["a"]}
    conn.state["dungeon_run"]["cleared"] = True
    FIN.main_side(conn)
    assert conn.run is None


def test_a_battle_saved_before_the_rewrite_can_be_finished(monkeypatch):
    from server.services import resume as RS
    LB, conn = bridge(monkeypatch, {})
    old = {"in_battle": True, "battle_mobs": {"source": "dungeon"}, "dungeon_mob_uid": 5, "fight": {"units": {}, "places": []}}
    conn.state[RS.KEY], conn.resuming = RS.freeze(old, ()), True
    assert LB.LR.load(conn) and conn.state["battle_mobs"]["mob"] == 5 and conn.state["fight"]["slots"] is None


# ---- 站位 ----
def test_everyone_gets_a_cell_of_their_own():
    cell = lambda place, i: (place[str(i)]["position"]["x"], place[str(i)]["position"]["y"])
    place = BS.deployment(None, 6, 9)
    assert [cell(place, i) for i in range(4)] == BS.ALLIES and [cell(place, 6 + k) for k in range(9)] == [*BS.ENEMIES, (7, 12)]
    assert len(place) == 16 and [place[k]["direction"] for k in ("0", "6", "15")] == [6, 1, 0]
    mine = [cell(BS.deployment([0, 0, 1, 0, 1, 0, 3, 5], 8, 1), i) for i in range(8)]
    assert mine[:2] == [(5, 10), (6, 10)] and mine[3] == (8, 15) and len(set(mine)) == 8 and all(5 <= x <= 11 and 10 <= y <= 15 for x, y in mine)
