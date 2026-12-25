"""一场战斗从开到收（services/battle_flow），和各模块在开战、分出胜负、点完结算时做的事。不依赖游戏数据。"""
import json
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.ids import C_BATTLE, C_CHALLENGE, C_DUNGEON, C_EXPLORATION, C_LEVEL              # noqa: E402
from server.modules import challenge, dungeon, endless_tower, monster_book, quest             # noqa: E402
from server.services import battle_flow as BF                      # noqa: E402
from server.services import challenge as CH                        # noqa: E402
from server.services import dungeon as DG                          # noqa: E402
from server.services.battle import start as BS                     # noqa: E402
from server.services.battle import state as S                      # noqa: E402

NOTHING = {"items": {}, "sepiths": {}, "exps": {}, "death": 0}
TEAM = {"roles_owned": [11, 12, 13], "role_uid_override": {"11": "u0", "12": "u1", "13": "u9"}, "deploy": [11, 12], "team_sub": [13]}
RUN = {DG.RUN: {"floors": ["f1", "f2"], "floor": 0, "instance": 1}}


def unit(order, side, hp, **extra):
    return {"order": order, "side": side, "uid": "u%d" % order, "role": order, "hp": hp, "ep": 5, "cp": 70, "pos": [order, 0], "size": 0, **extra}


def fight(ours=(30, 0), foes=(0, 0), **extra):
    """两个先发、一个替补。"""
    units = [unit(i, S.PLAYER, hp) for i, hp in enumerate(ours)] + [unit(len(ours) + i, S.ENEMY, hp, full=100) for i, hp in enumerate(foes)]
    return {"units": {u["order"]: u for u in units}, "bench": [unit(9, S.PLAYER, 9)], "turns": 6, "waves": [{"roles": [3]}], **extra}


class World:
    """一条连接的替身：每次调用一个事务。sent：发出的 (模块, 命令)；timers：排着的 (秒, 处理)；told：给剧情引擎的话。"""

    def __init__(self, modules=(), **state):
        self.state, self.sent, self.timers, self.told, self.events = state, [], [], [], Events()
        self.rows = {}
        for module in modules:
            module.subscribe(self.events)

    def __call__(self, fn, *args):
        ctx = Ctx(FixedClock(datetime(2026, 12, 26, 3, tzinfo=timezone.utc)), self.state, events=self.events, design=SimpleNamespace(row=lambda table, rid: self.rows.get((table, rid)), table=lambda name: {}),
                  timer=lambda seconds, fn, key=None, always=False: self.timers.append((seconds, fn, always)))
        out = fn(ctx, *args)
        ctx.commit()
        self.sent += [(m.index, (m.u32 or m.s32)[0][0], m) for m in ctx.out]
        ctx.run_later()
        return out

    def later(self):
        timers, self.timers = self.timers, []
        for _, fn, _ in timers:
            self(fn)

    @property
    def commands(self):
        return [m[:2] for m in self.sent]


@pytest.fixture(autouse=True)
def shells(monkeypatch):
    """发奖、剧情引擎、重推角色的替身。given：发了的东西；roles：重推角色时带不带等级。"""
    log = SimpleNamespace(given=[], roles=[], told=[])
    monkeypatch.setattr(BF, "earn", lambda ctx, battle: ({**NOTHING, "items": {}, "sepiths": {"32": 1}}, 1))
    monkeypatch.setattr(BF, "push_roles", lambda ctx, orbments, levels: log.roles.append(levels))
    monkeypatch.setattr(quest.ST, "play", lambda ctx, *args: log.told.append(args))
    for module in (challenge, endless_tower):
        monkeypatch.setattr(module, "give", lambda ctx, got: log.given.append({kind: v for kind, v in got.items() if v}))
    return log


# ---- 开战 ----
@pytest.fixture
def opened(monkeypatch):
    """(几战, 我方)，不真拼战斗状态。"""
    out = []
    monkeypatch.setattr(BF, "prepare", lambda ctx, waves, n, side: out.append((waves, side)) or {"units": {}})
    monkeypatch.setattr(BF, "announce", lambda ctx: None)
    return out


def test_a_battle_opens_with_the_main_team_and_what_the_last_one_left(opened):
    left, seen = {"u0": {"1": 30}}, []
    world = World(**TEAM, **RUN, deploy_slots=[1, 2], battle_condition=left, battle_result={"how": "won"}, fight={"lost": True})
    world.events.on("battle_opened", lambda ctx, booked: seen.append(booked["roles"]))
    spec, later = {"source": "dungeon", "roles": [1], "uids": ["a"], "cls": 0}, {"roles": [2], "uids": ["b"], "cls": 2}
    assert world(BF.begin, {**spec, "next": [later]})
    [(waves, side)] = opened
    assert side == {"condition": left, "starters": [(11, "u0"), (12, "u1")], "bench": [(13, "u9")], "slots": [1, 2]} and waves[1:] == [later]
    assert world.state["in_battle"] and world.state["battle_mobs"]["roles"] == [1, 2] and not world.state[BF.RESULT] and seen == [[1, 2]]
    world, own = World(battle_condition=left), {"starters": [(1, "x")], "bench": [], "slots": [3, 3]}      # 不在地城里：上一场剩的不带过来
    world(BF.begin, spec, own)
    assert opened[1][1] == {"condition": {}, **own} and not world.state[BF.CONDITION]


def test_a_battle_that_does_not_open_leaves_nothing(monkeypatch):
    world, seen = World(), []
    world.events.on("battle_opened", lambda ctx, booked: seen.append(1))
    monkeypatch.setattr(BF, "prepare", lambda *args: 1 / 0)
    assert not world(BF.begin, {"source": "training"}) and not any(world.state.values()) and not seen and not world.sent


def test_the_team_is_the_one_rearranged_in_the_dungeon_until_it_is_cleared():
    world = World(**TEAM, dungeon_run={"team": ["u9", "gone", "u0"]})
    side = world(BF.main_side)
    assert (side["starters"], side["bench"]) == ([(13, "u9"), (11, "u0")], [])
    world.state["dungeon_run"]["cleared"] = True
    side = world(BF.main_side)
    assert (side["starters"], side["bench"]) == ([(11, "u0"), (12, "u1")], [(13, "u9")])


def test_the_same_enemy_is_not_fought_twice(opened):
    world = World(**TEAM, **RUN, dungeon_mob_done={"f1": ["5"], "f2": ["6"]})
    spec = {"source": "dungeon", "roles": [1]}
    assert not world(dungeon.open_battle, 5, spec, world.state[DG.RUN]) and world.commands == [(C_DUNGEON, 514)] and not opened
    assert world.sent[0][2].strs == (("[[5,1,1,0]]",),)
    assert world(dungeon.open_battle, 6, spec, world.state[DG.RUN]) and world.state["battle_mobs"]["mob"] == 6
    assert not world(dungeon.open_battle, 7, spec, world.state[DG.RUN]) and len(opened) == 1             # 正在打


def test_a_story_battle_needs_a_lineup(monkeypatch, opened):
    monkeypatch.setattr(BF.DB, "rules", lambda path: {"60007": {"enemies": [[5, 2]], "lv": 9, "hp": 30}})
    world = World(**TEAM)
    world.rows = {("role", 5): {"_spd": 1, "_hp": 2, "_commonAtk": 6}, ("mob_group", 1619): {"_deployment": 2},
                  **{("trigger", t): {"_aBattleMobGroup": 1619, "_aBattleScene": 202} for t in (200001, 60007)}}
    world(BF.open_story, 200001)
    assert not opened
    world(BF.open_story, 60007)
    world(BF.open_story, 60007)                                    # 已经开了
    [([spec], _)] = opened
    assert (spec["roles"], spec["lv"], spec["group"], spec["scene"], spec["trigger_id"], spec["source"], spec["hp"]) == ([5, 5], 9, 1619, 202, 60007, "story", 30)


# ---- 分出胜负、点完结算 ----
def test_a_dungeon_win_keeps_the_condition_and_removes_the_enemy(shells):
    world = World((dungeon, quest), **RUN, in_battle=True, battle_mobs={"source": "dungeon", "mob": 5, "roles": [3, 3], "trigger_id": 0})
    won, reward, _ = world(BF.over, fight(ko=True))
    assert won == "true" and json.loads(reward)["sepiths"] == {"32": 1} and shells.told == [("killed", {3: 2})]
    assert world.state[BF.CONDITION] == {"u0": {"1": 30, "3": 5, "5": 70}, "u1": {"1": 1, "3": 5, "5": 70}, "u9": {"1": 9, "3": 5, "5": 70}}
    assert world.state["dungeon_ko"] == 1 and world.state["dungeon_mob_done"] == {"f1": ["5"]} and not world.state["in_battle"] and not world.sent
    world.state["player_level_push_pending"] = True
    world(BF.closed)
    assert world.commands == [(C_BATTLE, 209), (C_LEVEL, 513)] and not world.state["battle_mobs"] and not world.state[BF.RESULT]
    assert [t[0] for t in world.timers] == [BF.BACK, quest.TOWN_DELAY, BF.LEVELS]
    world.later()
    assert world.commands[2:] == [(C_DUNGEON, 514)] and shells.roles == [True] and len(shells.told) == 1     # 还在地城里，不看剧情
    world(BF.closed)                                               # 重复的只应答
    assert len(world.sent) == 4 and not world.timers


def test_losing_heals_the_team_and_a_retreat_does_not(shells):
    for foes, ours, how in (((9, 9), (0, 0), "lost"), ((9, 9), (30, 20), "fled")):
        world = World((dungeon,), **RUN, battle_mobs={"source": "dungeon", "mob": 5, "roles": [3]}, battle_condition={"u0": {"1": 40}}, fight={"lost": True})
        assert world(BF.over, fight(ours, foes))[:2] == ["false", json.dumps(NOTHING, separators=(",", ":"))] and world.state[BF.RESULT]["how"] == how
        world(BF.closed)
        assert "dungeon_mob_done" not in world.state and not world.state[BS.FIGHT]
        assert (bool(world.state[BF.CONDITION]), [t[0] for t in world.timers]) == ((False, [BF.HEAL]) if how == "lost" else (True, []))
        if how == "lost":
            world.state["in_battle"] = True                        # 已经又开了一场
            world.later()
            assert not shells.roles
            world(BF._refresh, False)
            world.state["in_battle"] = None
            world(BF._refresh, False)
            assert shells.roles == [False]


def test_a_failing_part_still_ends_the_battle_and_leaves_nothing_half_done(monkeypatch):
    def broken(ctx, booked, battle, how, reward):
        ctx.put("half", 1)
        ctx.send(1, u32=[[1]])
        raise ValueError
    monkeypatch.setattr(BF, "earn", lambda ctx, battle: 1 / 0)
    world, seen = World(battle_mobs={"source": "training"}), []
    world.events.on("battle_over", broken)
    world.events.on("battle_over", lambda ctx, reward, **data: seen.append(data["how"]) or reward["items"].update({"7": 1}))
    assert json.loads(world(BF.over, fight())[1]) == {**NOTHING, "items": {"7": 1}} and seen == ["won"]
    assert "half" not in world.state and not world.sent and world.state[BF.RESULT]["how"] == "won"


def test_story_goes_on_after_a_win_even_when_the_connection_is_gone(shells):
    for trigger, where, wait in ((60102, {}, BF.BACK), (60004, {}, quest.STORY_PROLOGUE), (60101, RUN, quest.STORY_IN_DUNGEON)):
        shells.told.clear()
        world = World((quest,), battle_mobs={"source": "story", "trigger_id": trigger, "roles": []}, **where)
        world(BF.over, fight())
        world(BF.closed)
        assert world.timers[0][0] == wait and world.timers[0][2] and world.state[quest.CLEARING] == trigger
        world.later()
        assert ("won", trigger) in shells.told and not world.state[quest.CLEARING]


def test_a_story_that_cannot_go_on_does_not_block_the_next_battle(monkeypatch):
    world = World((quest,), battle_mobs={"source": "story", "trigger_id": 60102, "roles": []})
    world(BF.over, fight())
    world(BF.closed)
    monkeypatch.setattr(quest.ST, "play", lambda *args: 1 / 0)
    world(world.timers[0][1])
    assert not world.state[quest.CLEARING]


def test_losing_in_the_prologue_goes_back_to_the_city(monkeypatch):
    monkeypatch.setattr(quest.CT, "city_maps", lambda design: {101: 101, 201: 100})

    def lose(**state):
        world = World((quest,), battle_mobs={"source": "story", "trigger_id": 60004}, **state)
        world(BF.over, fight((0, 0), (5,)))
        world(BF.closed)
        world.later()
        return [m.u32 for index, _, m in world.sent if index == C_EXPLORATION]
    assert lose() == [((5,), (101, 101))] and lose(last_city=201) == [((5,), (201, 100))]
    assert lose(**RUN) == [] and lose(quests={"101": {"status": 4}}) == []


def test_a_tower_floor_gives_its_first_clear_gift_once(shells, monkeypatch):
    row, stars = {"_id": 1, "_quest": 601}, []
    fakes = {"by_trigger": lambda design, t: row if t == 2001 else None, "clear_gift": lambda *a: {"currency": {16: 1100}, "items": {300011: 1}}, "clear_exp": lambda row: 0,
             "first_clear_gift": lambda *a: 901, "stars": lambda row: [71, 72], "clear_achievement": lambda *a: 0}
    for name, fake in fakes.items():
        monkeypatch.setattr(endless_tower.ET, name, fake)
    monkeypatch.setattr(endless_tower, "Rewards", lambda *tables: SimpleNamespace(resolve=lambda gift, force: {"currency": {16: 150}}))
    monkeypatch.setattr(endless_tower.AN, "achieve", lambda ctx, ids: stars.append(ids))
    booked = {"source": "tower", "trigger_id": 2001}
    for quests, told, given in (({}, [("force_accept", 601), ("force_finish", 601, False)], [{"currency": {16: 150}}]), ({"601": {"status": 4}}, [], [])):
        shells.given.clear(), shells.told.clear()
        world = World((endless_tower,), battle_mobs=booked, quests=quests)
        shown = json.loads(world(BF.over, fight())[1])
        assert (shown["items"], shown["sepiths"]) == ({"300011": 1}, {"32": 1, "16": 1100}) and stars.pop() == [71, 72]
        assert shells.given == [{"currency": {16: 1100}, "items": {300011: 1}}, *given] and shells.told == told
    monkeypatch.setattr(endless_tower.AN, "achieve", lambda ctx, ids: 1 / 0)
    assert json.loads(World((endless_tower,), battle_mobs=booked)(BF.over, fight())[1])["items"] == {}      # 没给成的不列出来
    shells.given.clear()
    World((endless_tower,), battle_mobs=booked)(BF.over, fight((0, 0), (5,)))
    assert not shells.given


@pytest.mark.parametrize("member", [False, True])
def test_a_raid_records_the_damage_whoever_wins(shells, monkeypatch, member):
    monkeypatch.setattr(CH, "fight_reward", lambda design: [(8056, 1), (261, 2)])
    monkeypatch.setattr(challenge.G, "member_rpcs", lambda s, now, power: [(562, [[1]], [["名单 %d" % s[CH.KEY]["guild_damage"]]])])
    monkeypatch.setattr(challenge, "total", lambda design, s: 0)
    world = World((challenge,), battle_mobs={"source": "raid"}, **({"guild": {"uid": "g"}} if member else {}))
    world(BF.over, fight((30, 0), (30, 90)))
    assert not world.sent and "challenge" not in world.state       # 输了还能续战，点完结算才算
    world(BF.closed)
    assert world.state["challenge"]["damage"] == 80 and shells.given == [{"items": {8056: 1, 261: 2}, **({"currency": {challenge.G.POINTS: challenge.G.RAID_POINTS}} if member else {})}]
    assert world.commands == [(C_BATTLE, 209), *([(562, 1)] if member else []), (C_CHALLENGE, 784), (C_CHALLENGE, 786)]
    assert not member or world.sent[1][2].strs == (("名单 80",),)
    assert json.loads(world.sent[-1][2].strs[0][0]) == [{"id": 8056, "count": 1}, {"id": 261, "count": 2}]
    assert world.state["achv_daily"]["counts"] == {"d_raid": 1, "d_raid_damage": 80} and world.state["raid_all"] == {"total": 80, "battles": 1, "best": 80}


def test_the_monster_book_counts_openings_wins_and_scans(monkeypatch):
    monkeypatch.setattr(monster_book, "entries", lambda design: {3, 4})
    world = World((monster_book,))
    world.rows["mob_group", 9] = {"_combatState": 2}
    booked = {"group": 9, "roles": [3, 3, 8], "cls": 2}
    world(lambda ctx: ctx.emit("battle_opened", booked=booked))
    for how in ("lost", "won"):
        world(lambda ctx: ctx.emit("battle_over", booked=booked, battle={}, how=how, reward={}))
    world(lambda ctx: ctx.emit("combat", what={"evade": 2, "sbreak": 0}, seen=[8], rank=5))
    assert world.state["combat_stats"] == {"total": 1, "common": 1, "initiative": 1, "victory": 1, "boss": 1, "evade": 2, "sbreak": 0, "arena_rank": 5}
    assert world.state["monster_book"] == {"meet": {"3": 1}, "watch": {"8": True}} and [c for _, c in world.commands] == [516 + 1, 514, 517, 517, 515, 517]


def test_fights_without_a_reward_screen_send_none():
    seen = []
    world = World(battle_mobs={"source": "arena", "kits": []})
    world.events.on("battle_over", lambda ctx, how, **data: seen.append(how))
    assert world(BF.over, fight())[1] == "null"
    world(BF.forfeit, fight(waves=[{"source": "arena", "kits": []}]))
    world(BF.forfeit, fight(waves=[{"source": "dungeon"}]))        # 别的来源放弃了就当没打
    assert seen == ["won", "won"]


def test_force_quit_finishes_whatever_was_left(monkeypatch, shells):
    monkeypatch.setattr(CH, "fight_reward", lambda design: [])
    world = World((dungeon,), **RUN, in_battle=True, battle_mobs={"source": "dungeon", "mob": 5})
    world(BF.force_quit, fight((30, 0), (5,)))                     # 还在打的算输，连同之前的血量
    assert not world.sent and not any(world.state.get(key) for key in ("in_battle", "battle_mobs", BF.RESULT, BF.CONDITION))
    world = World((challenge,), battle_mobs={"source": "raid"}, battle_result={"how": "won", "damage": 7})
    world(BF.force_quit, None)                                     # 赢了停在结算的
    assert world.state["challenge"]["damage"] == 7 and not world.sent
    world = World()
    world(BF.force_quit, None)
    assert world.state == {}


# ---- 续玩 ----
def bridge(state):
    from server import legacy_bridge as LB
    conn = LB.LegacyConn.__new__(LB.LegacyConn)
    conn.state = state
    return LB, conn


def test_a_paid_continue_is_saved_at_once(monkeypatch):
    LB, conn = bridge({"in_battle": True, "battle_mobs": {}, "fight": {"again": 2, "units": {}}})
    saves, conn.resuming, conn.snapshot = [], False, True
    monkeypatch.setattr(LB.LR, "persist", lambda c, frozen: saves.append(frozen["battle"] and frozen["state"]["fight"]))
    monkeypatch.setattr(LB.LR, "saved_keys", lambda: ())
    LB.LR.after(conn)
    LB.LR.after(conn)
    assert saves == [repr(conn.state["fight"])] and not conn.snapshot


@pytest.mark.parametrize("source, extra, key, value", [("dungeon", {"dungeon_mob_uid": 5}, "mob", 5), ("training", {"quickbattle": {"te": 1003}}, "te", 1003)])
def test_a_battle_saved_before_the_rewrite_can_be_finished(source, extra, key, value):
    from server.services import resume as RS
    LB, conn = bridge({})
    old = {"in_battle": True, "battle_mobs": {"source": source}, "fight": {"units": {}, "places": []}, **extra}
    conn.state[RS.KEY], conn.resuming = RS.freeze(old, ()), True
    assert LB.LR.load(conn) and conn.state["battle_mobs"][key] == value and conn.state["fight"]["slots"] is None


# ---- 站位 ----
def test_everyone_gets_a_cell_of_their_own():
    cell = lambda place, i: (place[str(i)]["position"]["x"], place[str(i)]["position"]["y"])
    place = BS.deployment(None, 6, 9)
    assert [cell(place, i) for i in range(4)] == BS.ALLIES and [cell(place, 6 + k) for k in range(9)] == [*BS.ENEMIES, (7, 12)]
    assert len(place) == 16 and [place[k]["direction"] for k in ("0", "6", "15")] == [6, 1, 0]
    mine = [cell(BS.deployment([0, 0, 1, 0, 1, 0, 3, 5], 8, 1), i) for i in range(8)]
    assert mine[:2] == [(5, 10), (6, 10)] and mine[3] == (8, 15) and len(set(mine)) == 8 and all(5 <= x <= 11 and 10 <= y <= 15 for x, y in mine)
