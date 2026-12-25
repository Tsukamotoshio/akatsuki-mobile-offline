"""断线续玩（services/resume、modules/exploration 的 Reconnected、重连进本）。不依赖游戏数据。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                               # noqa: E402
from server.core.dispatch import Router                           # noqa: E402
from server.ids import C_BATTLE, C_DUNGEON, C_EXPLORATION, C_GENERAL, S_BATTLE, S_DUNGEON, S_EXPLORATION   # noqa: E402
from server.modules import dungeon, exploration, general                 # noqa: E402
from server.net.rpc import Rpc                                    # noqa: E402
from server.services import battle_resume as BR                    # noqa: E402
from server.services import cities as CT                          # noqa: E402
from server.services import dungeon as DG                         # noqa: E402
from server.services import resume as RS                          # noqa: E402

QUESTS = {"101": {"status": 4}}
RUN = {"instance": 101, "section": 101, "floors": ["a", "b"], "floor": 0, "ap": 5, "paid": True, "opened": ["0:20", "0:30"], "dynamic": [[40, 2, 101, "x", []]]}
FLOORS = {"floors": {"a": {"born": 9, "born_at": [32, 56], "interacts": [[10, 1, 501, "", []], [20, 2, 101, "", []], [21, 2, 101, "", []], [30, 3, 0, "", []]]}}}


class Design:
    def row(self, name, rid):
        return {"_defalutCP": 25}



def test_freeze_keeps_everything_that_is_not_saved_and_thaw_restores_it():
    state = {"quests": QUESTS, "in_battle": True, "cp": {0: 25, 4: 0}, "tarry_sent": {(0, 1, 10): 80}, "used": {1, 2}, "timer": object()}
    frozen = json.loads(json.dumps(RS.freeze(state, ["quests"])))                                     # 要进 JSON 存档
    assert frozen["battle"] and "quests" not in frozen["state"]
    assert RS.thaw(frozen) == {"in_battle": True, "cp": {0: 25, 4: 0}, "tarry_sent": {(0, 1, 10): 80}, "used": {1, 2}}   # 读不回来的略过


@pytest.mark.parametrize("quests, battle, run, expected", [
    (QUESTS, True, None, True), (QUESTS, False, None, False), (QUESTS, False, RUN, True), (QUESTS, False, dict(RUN, cleared=True), False),
    ({"101": {"status": 3}}, True, None, False), ({}, False, RUN, True)])
def test_wanted(quests, battle, run, expected):
    assert RS.wanted({"quests": quests, RS.KEY: {"battle": battle, "state": {}}}, run) is expected


def test_unit_uses_the_values_of_now_over_the_prototype():
    got = RS.unit(0, {"id": 1, "uid": "p0", "attribute": {"1": 999, "10": 50}}, RS.PLAYER, True, 300, ep=0, cp=40, max_hp=900, flags={"1": 0},
                  tarry=[(1, 10, 80), (2, 3, 50)], spelling={"skill": 77, "target": 0, "point": [3, 4]})
    assert got["attribute"] == {"1": 300, "2": 900, "3": 0, "5": 40, "10": 50} and got["resume"] and got["faction"] == 0
    assert got["skill_tarry_change"] == {"10": 80} and got["spelling_tarry_change"] == {"3": 50} and got["status_flag"] == {"1": 0}
    assert got["spelling_info"] == {"skill_id": 77, "target_uid": "", "target_battle_order": 0, "target_point": {"x": 3, "y": 4}}
    on_unit = RS.unit(0, {}, RS.PLAYER, True, 300, spelling={"skill": 77, "target": 4, "point": None})["spelling_info"]
    assert on_unit["target_battle_order"] == 5 and on_unit["target_point"] is None                    # 格子和单位只给一样
    assert "spelling_info" not in RS.unit(1, {}, RS.ENEMY, True, 5)


def call(session, index, **buckets):
    router = Router()
    exploration.register(router)
    dungeon.register(router)
    ctx = Ctx(None, session, design=Design())
    out = router.dispatch(ctx, Rpc.make(index, **buckets))
    ctx.run_later()
    return out


@pytest.fixture(autouse=True)
def pushed(monkeypatch):
    """214 的内容和探索同步不真拼。"""
    monkeypatch.setattr(BR, "go_on", lambda ctx: ctx.send(C_BATTLE, u32=[[RS.RESUME], []]) or True)
    monkeypatch.setattr(CT, "sync_rpcs", lambda ctx: [(C_EXPLORATION, [[3], []], [])])


def offered(state, **session):
    """登录后、还没选续不续的会话。"""
    return {RS.KEY: RS.freeze(state, ["quests"]), RS.OFFER: True, **session}


def test_continue_outside_a_dungeon_resumes_the_battle_or_syncs_again(monkeypatch):
    session = offered({"in_battle": True, "turn": 1})
    out = call(session, S_EXPLORATION, u32=[[144], [0]])
    assert [(r.index, r.u32[0]) for r in out] == [(C_BATTLE, (RS.RESUME,))] and session["turn"] == 1
    session["turn"] = 2
    call(session, S_EXPLORATION, u32=[[144], [0]])
    assert session["turn"] == 2                                                                         # 重复的不再装一遍
    assert [r.index for r in call({}, S_EXPLORATION, u32=[[144], [0]])] == [C_EXPLORATION]
    monkeypatch.setattr(BR, "go_on", lambda ctx: False)                                                 # 拼不出来
    assert [r.index for r in call(offered({"in_battle": True}), S_EXPLORATION, u32=[[144], [0]])] == [C_EXPLORATION]


@pytest.fixture
def team(monkeypatch):
    monkeypatch.setattr(dungeon, "fighters", lambda ctx, run: [[{"id": 1, "uid": "p0"}, {"id": 2, "uid": "p1"}], []])


def test_continue_in_a_dungeon_rebuilds_the_floor_then_the_battle(monkeypatch, team):
    monkeypatch.setattr(DG, "floors", lambda path=None: FLOORS)
    session = offered({"in_battle": True, "dungeon_mob_done": {"a": ["10"], "b": ["11"]}, "battle_condition": {"p0": {"1": 50, "5": 80}}}, **{DG.RUN: RUN})
    [reply] = call(session, S_DUNGEON, s32=[[20], [0]])
    assert reply.index == C_DUNGEON and reply.s32 == ((DG.REPLY_ENTER,), (101, 1, 0))
    floor, interacts, team, *rest = reply.strs[0]
    assert json.loads(floor)["3"] == "a" and rest == ["32", "56", "0", "[]"]
    assert json.loads(interacts) == [[10, 1, 1, 0], [20, 2, 1, 1], [30, 3, 0, 1]]                       # 打掉的敌人、开过的宝箱、开了的门；没动过的不列
    [[a, b], []] = json.loads(team)
    assert a["attribute"] == {"1": 50, "5": 80} and b["attribute"] == {"5": 25.0}                       # 没有账本的照进本时的样子
    out = call(session, S_DUNGEON, s32=[[18], [1]])
    assert [r.index for r in out] == [C_DUNGEON, C_BATTLE]
    session.pop("in_battle")
    assert [r.index for r in call(session, S_DUNGEON, s32=[[18], [1]])] == [C_DUNGEON]


@pytest.mark.parametrize("run, choice", [(RUN, 1), (None, 0), (dict(RUN, cleared=True), 0)])
def test_giving_up_or_having_no_run_goes_back_to_the_district(run, choice):
    session = offered({"in_battle": True}, **{DG.RUN: run})
    [reply] = call(session, S_DUNGEON, s32=[[20], [choice]])
    assert reply.index == C_GENERAL and reply.u32 == ((532,), (16,)) and reply.strs == ((),)
    assert not session[DG.RUN] and not session[RS.KEY] and not session[RS.OFFER] and "in_battle" not in session


def test_giving_up_a_battle_needs_no_reply():
    session = offered({"in_battle": True})
    assert call(session, S_EXPLORATION, u32=[[144], [1]]) == [] and not session[RS.KEY] and "in_battle" not in session


@pytest.mark.parametrize("run, checkpoint", [(RUN, 32), (None, 16), (dict(RUN, cleared=True), 16)])
def test_login_checkpoint(run, checkpoint):
    assert json.loads(general.sync_json({DG.RUN: run}))["checkpoint_id"] == checkpoint


def test_reconnecting_stands_where_the_last_interaction_was(monkeypatch, team):
    monkeypatch.setattr(DG, "floors", lambda path=None: FLOORS)
    session = {DG.RUN: dict(RUN, opened=[])}
    call(session, S_DUNGEON, s32=[[2], [30, 3, 40, 41]])                                        # 开门；整数后两个是队长站的格子
    call(session, S_DUNGEON, s32=[[2], [999, 3, 1, 1]])                                         # 不在这层上的不算
    [reply] = call(session, S_DUNGEON, s32=[[20], [0]])
    assert reply.strs[0][3:5] == ("40", "41")
    DG.next_floor(session)
    assert not session[DG.RUN]["at"]


def test_an_opened_gate_is_remembered_once():
    s = {DG.RUN: dict(RUN, opened=[])}
    DG.mark_opened(s, 30)
    DG.mark_opened(s, 30)
    assert s[DG.RUN]["opened"] == ["0:30"]


def test_what_is_kept_and_when():
    rpc = Rpc.make(S_BATTLE, u32=[[RS.START_TURN], []])
    state = {"quests": QUESTS, "in_battle": True, "turn": 1, "_power_seen": (5, 1.0)}
    assert not RS.after(state, ["quests"]) and RS.before(state, ["quests"], [rpc]) and not RS.before(state, ["quests"], [rpc])       # 没变的不再写
    assert state[RS.KEY] == {"battle": True, "state": {"in_battle": "True", "turn": "1"}}               # 存档里有的、只属于这条连接的不存
    state["turn"] = 2
    assert not RS.after(state, ["quests"]) and not RS.before(state, ["quests"], [])                     # 战斗里只在回合边界
    state[RS.NOW] = True
    assert RS.after(state, ["quests"]) and state[RS.KEY]["state"]["turn"] == "2" and RS.NOW not in state     # 刚付钱续战
    state["in_battle"] = None
    assert RS.after(state, ["quests"]) and state[RS.KEY] is None and not RS.after(state, ["quests"])     # 街区里没什么可存
    state[DG.RUN] = RUN
    assert RS.after(state, ["quests", DG.RUN]) and not state[RS.KEY]["battle"]
    state.update({RS.OFFER: True, "turn": 3})
    assert not RS.after(state, ["quests", DG.RUN])                                                      # 还没决定续不续，别冲掉
