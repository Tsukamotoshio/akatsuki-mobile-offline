"""断线续玩（services/resume、modules/exploration 的 Reconnected、重连进本）。不依赖游戏数据。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                               # noqa: E402
from server.core.dispatch import Router                           # noqa: E402
from server.ids import C_BATTLE, C_DUNGEON, C_GENERAL, S_DUNGEON, S_EXPLORATION   # noqa: E402
from server.modules import dungeon, exploration, general                 # noqa: E402
from server.net.rpc import Rpc                                    # noqa: E402
from server.services import dungeon as DG                         # noqa: E402
from server.services import resume as RS                          # noqa: E402

QUESTS = {"101": {"status": 4}}
RUN = {"instance": 101, "section": 101, "floors": ["a", "b"], "floor": 0, "ap": 5, "paid": True, "opened": ["0:20", "0:30"], "dynamic": [[40, 2, 101, "x", []]]}
FLOORS = {"floors": {"a": {"born": 9, "born_at": [32, 56], "interacts": [[10, 1, 501, "", []], [20, 2, 101, "", []], [21, 2, 101, "", []], [30, 3, 0, "", []]]}}}


class Design:
    def row(self, name, rid):
        return {"_defalutCP": 25}


def uid_of(order):
    return {0: "p0", 1: "p1", 4: "e0"}.get(order)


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


def test_observed_attributes_follow_updates_and_role_changes_and_reset_with_a_new_battle():
    state = {}
    RS.observe_battle(state, RS.ATTR_UPDATE, [0, 6, 100], [], uid_of)
    RS.observe_battle(state, RS.ATTR_UPDATE, [0, 6, 120], [], uid_of)
    RS.observe_battle(state, RS.CHANGE, [0, 0, 4], ["{}"], uid_of)                                      # 取消换人
    assert RS.view(state)["attrs"] == {0: {"6": 120}}
    RS.observe_battle(state, RS.CHANGE, [1, 0, 4], ["{}"], uid_of)
    assert RS.view(state)["attrs"] == {0: {}, 4: {"6": 120}}
    RS.observe_battle(state, RS.START_BATTLE, [], ["1"], uid_of)
    assert RS.view(state)["attrs"] == {}


def test_observed_statuses_come_from_status_messages_and_battle_messages():
    def change(kind, sid, event=0):
        return {"status_change": kind, "status": {"id": sid, "case_params": [1], "tick_counter": 0, "event_counter": event}}
    state = {}
    RS.observe_status(state, RS.APPEND, [], [json.dumps({"uid": "p0", "status": change(1, 7)["status"]})])
    RS.observe_status(state, RS.TICK, [7], ["p0"])
    RS.observe_status(state, RS.EVENT, [7], ["nobody"])                                                # 没有的不管
    info = [{"attackees_info": {"4": {"status": [change(1, 8), change(1, 9)]}, "1": {}}, "extra_status": {"4": [change(2, 9)], "77": [change(1, 5)]}}]
    RS.observe_battle(state, 203, [], [json.dumps(info), "plain text"], uid_of)
    pools = json.loads(RS.status_json(state))["pools"]
    assert [(s["id"], s["tick_counter"]) for s in pools["p0"]] == [(7, 1)] and [s["id"] for s in pools["e0"]] == [8] and set(pools) == {"p0", "e0"}
    RS.observe_battle(state, 203, [], [json.dumps([{"attackees_info": {"4": {"status": [change(3, 8, 2)]}}}])], uid_of)
    assert json.loads(RS.status_json(state))["pools"]["e0"][0]["event_counter"] == 2
    RS.observe_status(state, RS.REMOVE, [8], ["e0"])
    assert "e0" not in json.loads(RS.status_json(state))["pools"]


def test_unit_uses_the_ledger_over_the_last_sent_attributes():
    state = {RS.VIEW: {"attrs": {0: {"1": 999, "10": 50}}, "status": {}}}
    got = RS.unit(state, 0, {"id": 1, "uid": "p0"}, RS.PLAYER, True, 300, ep=0, cp=40, max_hp=900, flags={"1": 0},
                  tarry=[(1, 10, 80), (2, 3, 50)], spelling={"skill": 77, "target": 0, "point": [3, 4]})
    assert got["attribute"] == {"1": 300, "2": 900, "3": 0, "5": 40, "10": 50} and got["resume"] and got["faction"] == 0
    assert got["skill_tarry_change"] == {"10": 80} and got["spelling_tarry_change"] == {"3": 50} and got["status_flag"] == {"1": 0}
    assert got["spelling_info"] == {"skill_id": 77, "target_uid": "", "target_battle_order": 0, "target_point": {"x": 3, "y": 4}}
    on_unit = RS.unit(state, 0, {}, RS.PLAYER, True, 300, spelling={"skill": 77, "target": 4, "point": None})["spelling_info"]
    assert on_unit["target_battle_order"] == 5 and on_unit["target_point"] is None                    # 格子和单位只给一样
    assert "spelling_info" not in RS.unit(state, 1, {}, RS.ENEMY, True, 5)


class Legacy(dict):
    """旧实现的那几样：装回状态、放弃、拼 214。"""

    def __init__(self, session, restored):
        super().__init__(resume_load=self.load, resume_drop=lambda run: self.calls.append(("drop", run)),
                         resume_battle=lambda: [(C_BATTLE, [[RS.RESUME], []], [[]], [["1"]])],
                         team_roles=lambda: [[{"id": 1, "uid": "p0"}, {"id": 2, "uid": "p1"}], []],
                         team_condition=lambda: {"p0": {"1": 50, "5": 80}}, exploration_sync=lambda: self.calls.append("sync"))
        self.session, self.restored, self.calls = session, restored, []

    def load(self, run):
        self.session.update(self.restored)
        return bool(self.session.get("in_battle"))


def call(session, legacy, index, **buckets):
    router = Router()
    exploration.register(router)
    dungeon.register(router)
    return router.dispatch(Ctx(None, session, design=Design(), legacy=legacy), Rpc.make(index, **buckets))


def test_continue_outside_a_dungeon_resumes_the_battle_or_syncs_again():
    session = {}
    out = call(session, Legacy(session, {"in_battle": True}), S_EXPLORATION, u32=[[144], [0]])
    assert [(r.index, r.u32[0]) for r in out] == [(C_BATTLE, (RS.RESUME,))]
    session, legacy = {}, Legacy({}, {})
    assert call(session, legacy, S_EXPLORATION, u32=[[144], [0]]) == [] and legacy.calls == ["sync"]
    legacy = Legacy({}, {"in_battle": True})
    legacy["resume_battle"] = lambda: []                                                               # 拼不出来
    assert call({}, legacy, S_EXPLORATION, u32=[[144], [0]]) == [] and legacy.calls == ["sync"]


def test_continue_in_a_dungeon_rebuilds_the_floor_then_the_battle(monkeypatch):
    monkeypatch.setattr(DG, "floors", lambda path=None: FLOORS)
    session = {DG.RUN: RUN}
    legacy = Legacy(session, {"in_battle": True, "dungeon_mob_done": {"a": ["10"], "b": ["11"]}})
    [reply] = call(session, legacy, S_DUNGEON, s32=[[20], [0]])
    assert reply.index == C_DUNGEON and reply.s32 == ((DG.REPLY_ENTER,), (101, 1, 0))
    floor, interacts, team, *rest = reply.strs[0]
    assert json.loads(floor)["3"] == "a" and rest == ["32", "56", "0", "[]"]
    assert json.loads(interacts) == [[10, 1, 1, 0], [20, 2, 1, 1], [30, 3, 0, 1]]                       # 打掉的敌人、开过的宝箱、开了的门；没动过的不列
    [[a, b], []] = json.loads(team)
    assert a["attribute"] == {"1": 50, "5": 80} and b["attribute"] == {"5": 25.0}                       # 没有账本的照进本时的样子
    out = call(session, legacy, S_DUNGEON, s32=[[18], [1]])
    assert [r.index for r in out] == [C_DUNGEON, C_BATTLE]
    session.pop("in_battle")
    assert [r.index for r in call(session, legacy, S_DUNGEON, s32=[[18], [1]])] == [C_DUNGEON]


@pytest.mark.parametrize("run, choice", [(RUN, 1), (None, 0), (dict(RUN, cleared=True), 0)])
def test_giving_up_or_having_no_run_goes_back_to_the_district(run, choice):
    session = {DG.RUN: run}
    legacy = Legacy(session, {})
    [reply] = call(session, legacy, S_DUNGEON, s32=[[20], [choice]])
    assert reply.index == C_GENERAL and reply.u32 == ((532,), (16,)) and reply.strs == ((),)
    assert not session[DG.RUN] and legacy.calls == [("drop", run)]


def test_giving_up_a_battle_needs_no_reply():
    legacy = Legacy({}, {})
    assert call({}, legacy, S_EXPLORATION, u32=[[144], [1]]) == [] and legacy.calls == [("drop", None)]


@pytest.mark.parametrize("run, checkpoint", [(RUN, 32), (None, 16), (dict(RUN, cleared=True), 16)])
def test_login_checkpoint(run, checkpoint):
    assert json.loads(general.sync_json({DG.RUN: run}))["checkpoint_id"] == checkpoint


def test_reconnecting_stands_where_the_last_interaction_was(monkeypatch):
    monkeypatch.setattr(DG, "floors", lambda path=None: FLOORS)
    session = {DG.RUN: dict(RUN, opened=[])}
    legacy = Legacy(session, {})
    call(session, legacy, S_DUNGEON, s32=[[2], [30, 3, 40, 41]])                                        # 开门；整数后两个是队长站的格子
    call(session, legacy, S_DUNGEON, s32=[[2], [999, 3, 1, 1]])                                         # 不在这层上的不算
    [reply] = call(session, legacy, S_DUNGEON, s32=[[20], [0]])
    assert reply.strs[0][3:5] == ("40", "41")
    DG.next_floor(session)
    assert not session[DG.RUN]["at"]


def test_an_opened_gate_is_remembered_once():
    s = {DG.RUN: dict(RUN, opened=[])}
    DG.mark_opened(s, 30)
    DG.mark_opened(s, 30)
    assert s[DG.RUN]["opened"] == ["0:30"]


def test_entering_a_dungeon_drops_the_ledger_of_the_last_battle():
    from server.legacy_bridge import LegacyConn
    conn = LegacyConn.__new__(LegacyConn)
    conn._dungeon_reset = lambda: None
    conn.state = {"role_hp": [37], "role_ep": {0: 5}, "cp": {0: 150}, "tower_party": [1], "quests": QUESTS}
    conn._dungeon_mirror(RUN)
    assert not {"role_hp", "role_ep", "cp", "tower_party"} & set(conn.state) and conn.state["quests"] == QUESTS
    conn.state["role_hp"] = [50]
    conn._dungeon_mirror(dict(RUN, floor=1))                                                           # 下一层：血量接着用
    assert conn.state["role_hp"] == [50]


def test_a_repeated_continue_does_not_roll_the_session_back():
    from types import SimpleNamespace
    from server import legacy_resume as LR
    conn = SimpleNamespace(resuming=True, state={RS.KEY: RS.freeze({"in_battle": True, "turn": 1}, [])})
    assert LR.load(conn) and conn.state["turn"] == 1
    conn.state["turn"] = 2
    assert LR.load(conn) and conn.state["turn"] == 2
