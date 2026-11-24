"""训练活动（services/training_event 和 modules/training_event）：同步的五个字典、通关记账、进关的校验和花费、Sync / Execute 路由。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_ENERGY, C_TRAINING_EVENT, S_TRAINING_EVENT  # noqa: E402
from server.modules import training_event as N                    # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services import training_event as TE                  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=JST)                     # 周五（日曜 = 1 → 金曜 = 6）
NOW_TS = NOW.timestamp()
KEY = 8018


def row(te, **kw):
    r = {"_id": te, "_book": 1, "_type": 1, "_quest": 0, "_trigger": 0, "_action": 5001, "_ap": 5, "_dailyTimes": -1, "_cStage": 0, "_cTrigger": 0, "_weekday": "",
         "_dateStart": "", "_dateEnd": "", "_dateTimeZone": 9, "_consumItem": 0}
    r.update(kw)
    return r


ITEMS_OFF = {"_cItem%d%s" % (n, k): 0 for n in (1, 2, 3) for k in ("Id", "Cmp", "Val", "Backpack")}
TABLES = {
    "training_event": {r["_id"]: r for r in (
        row(1), row(2, _cStage=1), row(3, _weekday="6"), row(4, _weekday="2,3"), row(5, _dailyTimes=2),
        row(6, _dateStart="202611200000", _dateEnd="202611201159"), row(7, _dateStart="202611201200", _dateEnd="202611210600"),
        row(8, _quest=10), row(9, _cTrigger=900), row(10, _ap=0, _consumItem=KEY), row(11, _ap=50),
        row(12, _book=2, _weekday="6", _dateStart="202611200600", _dateEnd="202611210559"))},
    "quest": {10: {"_id": 10, "_stepCount": 1, "_triggerOnQualify": 0, "_triggerOnBrowse": 0, "_triggerOnReward": 0, "_stepTriggersOnCheck": [0] * 20}},
    "trigger": {900: {**ITEMS_OFF, "_cItemEnabled": True, "_cItem1Id": KEY, "_cItem1Cmp": 1, "_cItem1Val": 1, "_id": 900}},
    "energy": {t: {"_energyDefault": d, "_energyCapDefault": c, "_energyAutoFillType": 0, "_energyAutoFillParam": p}
               for t, (d, c, p) in {1: (40, 40, "360"), 16: (8, 8, "3600"), 17: (3, 3, "3600"), 256: (3, 3, "21600"), 4096: (10, 10, "900")}.items()},
    "item": {KEY: {"_class": 2, "_setting": 14, "_storage_stack": 99}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


D = Design()


def test_sync_data_has_all_five_dictionaries_with_string_keys():
    assert TE.sync_data({}) == {"hidden": {}, "reward": {}, "reset": {}, "entrance": {}, "purchase": {}}
    s = {"training_cleared": {"1001": 1}, "qb_entrance": {1002: 2}, "qb_purchase": {"1": 1}}
    assert TE.sync_data(s) == {"hidden": {}, "reward": {"1001": 1}, "reset": {}, "entrance": {"1002": 2}, "purchase": {"1": 1}}


def test_mark_cleared_is_idempotent_and_keeps_the_old_ones():
    s = {"training_cleared": {"1": 1}}
    TE.mark_cleared(s, 2)
    TE.mark_cleared(s, 2)
    TE.mark_cleared(s, "3")
    assert s["training_cleared"] == {"1": 1, "2": 1, "3": 1}


def call(session, rid=7, enter=lambda: None, tutorial=lambda: None):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(NOW), session, design=None, legacy={"training_enter": enter, "training_tutorial": tutorial})
    return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[1]], u64=[[rid]]))


def test_sync_route_replies_with_the_request_id_the_server_time_and_the_five_dictionaries():
    s = {"training_cleared": {"5": 1}, "qb_entrance": {"6": 3}}
    [out] = call(s)
    assert out.index == C_TRAINING_EVENT and out.u32 == ((17,), (0, int(NOW_TS) + 9 * 3600)) and out.u64 == ((7,),)
    assert json.loads(out.strs[0][0]) == {"hidden": {}, "reward": {"5": 1}, "reset": {}, "entrance": {"6": 3}, "purchase": {}}


def test_sync_route_lets_the_old_code_settle_first_and_sees_what_it_changed():
    def enter():
        s["qb_entrance"] = {}                      # 旧代码每日复位直接改会话状态；应答要是复位之后的
    s = {"qb_entrance": {"6": 3}}
    [out] = call(s, enter=enter)
    assert json.loads(out.strs[0][0])["entrance"] == {}


def test_a_failing_tutorial_trigger_does_not_swallow_the_sync_reply():
    def broken():
        raise RuntimeError("教学点火出错")
    out = call({}, tutorial=broken)
    assert [o.u32[0] for o in out] == [(17,)]


def test_tutorial_runs_after_the_reply_is_queued():
    ran = []
    out = call({}, tutorial=lambda: ran.append(1))
    assert ran == [1] and len(out) == 1


def test_sync_and_execute_are_the_taken_over_routes():
    router = Router()
    N.register(router)
    assert sorted(c for i, c in router.routes() if i == S_TRAINING_EVENT) == [1, 2]


def stage_state(**extra):
    s = {"energies": {}, "items": {}, "item_slot_next": 1, "currencies": {}, "quests": {}, "player_lv": 1}
    s.update(extra)
    return s


def refused(te, s=None, now=NOW_TS):
    try:
        TE.startable(D, s or stage_state(), te, now)
    except TE.Refused:
        return True
    return False


def test_plain_stages_open_and_the_prerequisite_stage_must_be_cleared():
    assert not refused(1) and refused(2)
    assert not refused(2, stage_state(training_cleared={"1": 1}))
    assert TE.cleared(D, stage_state(training_cleared={"1": 1}), 1) and not TE.cleared(D, stage_state(), 1)


def test_weekday_is_counted_from_sunday_one_after_the_six_o_clock_reset():
    assert not refused(3) and refused(4)                                       # 周五 = 6
    before = datetime(2026, 11, 21, 5, 59, tzinfo=JST).timestamp()              # 周六 05:59：还算周五
    after = datetime(2026, 11, 21, 6, 0, tzinfo=JST).timestamp()
    assert not refused(3, now=before) and refused(3, now=after)
    sunday = datetime(2026, 11, 22, 7, 0, tzinfo=JST).timestamp()
    assert refused(4, now=sunday) and not refused(1, now=sunday)                # 周日 = 1，不在 2,3


def test_date_window_start_inclusive_end_exclusive_in_the_row_time_zone():
    assert not refused(6, now=NOW_TS - 120) and refused(6, now=NOW_TS - 60)    # 结束 11:59:00，不含
    assert refused(7, now=NOW_TS - 1) and not refused(7, now=NOW_TS)
    assert not refused(12) and refused(12, now=datetime(2026, 11, 21, 6, 0, tzinfo=JST).timestamp())


def test_quest_stage_needs_a_startable_quest_and_trigger_conditions_must_hold():
    assert not refused(8)                                                       # 任务表里有、没有接取条件 = 可接
    assert refused(9) and not refused(9, stage_state(items={str(KEY): {"slot": 1, "a": 1}}))


def test_daily_times_limit_counts_todays_entrances():
    assert not refused(5, stage_state(qb_entrance={"5": 1})) and refused(5, stage_state(qb_entrance={"5": 2}))


def test_unknown_stage_is_refused():
    assert refused(999)


def test_enter_spends_ap_and_counts_the_entrance():
    s = stage_state()
    r = TE.enter(D, s, EN.Rules(D), D.row("training_event", 1), 1, NOW_TS)
    assert len(r["ap_updates"]) == 1
    assert EN.get(s, EN.Rules(D), EN.ACTION, NOW_TS) == 35 and s["qb_entrance"] == {"1": 1}
    TE.enter(D, s, EN.Rules(D), D.row("training_event", 1), 1, NOW_TS)
    assert s["qb_entrance"] == {"1": 2}


def test_enter_refuses_without_enough_ap_or_the_item_and_takes_one_item():
    with pytest.raises(TE.Refused):
        TE.enter(D, stage_state(), EN.Rules(D), D.row("training_event", 11), 11, NOW_TS)            # 要 50 AP，只有 40
    with pytest.raises(TE.Refused):
        TE.enter(D, stage_state(), EN.Rules(D), D.row("training_event", 10), 10, NOW_TS)            # 缺入场道具
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    r = TE.enter(D, s, EN.Rules(D), D.row("training_event", 10), 10, NOW_TS)
    assert r["changes"] and s["items"][str(KEY)]["a"] == 1


def execute(session, te, calls=None):
    router = Router()
    N.register(router)
    calls = calls if calls is not None else []
    legacy = {"training_enter": lambda: calls.append("enter"), "training_tutorial": lambda: None,
              "training_prepare": lambda t: calls.append(("prepare", t)), "training_run": lambda t: calls.append(("run", t))}
    ctx = Ctx(FixedClock(NOW), session, design=D, legacy=legacy)
    return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[2], [te]], u64=[[9]]))


def test_execute_updates_ap_then_replies_zero_and_the_stage_and_runs_the_old_code_around_it():
    s = stage_state()
    calls = []
    out = execute(s, 1, calls)
    assert [o.index for o in out] == [C_ENERGY, C_TRAINING_EVENT]
    assert out[1].u32 == ((18,), (0, 1, 1, 0)) and out[1].u64 == ((9,),)             # [错误码, 关卡, 今天的进入次数, 通关标记]
    assert calls == ["enter", ("prepare", 1), ("run", 1)] and s["qb_entrance"] == {"1": 1}
    assert EN.get(s, EN.Rules(D), EN.ACTION, NOW_TS) == 35


def test_execute_with_an_entry_item_replies_and_pushes_the_backpack_change_through_a_real_work_copy():
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    calls = []
    out = execute(s, 10, calls)
    assert [o.index for o in out] == [C_BACKPACK, C_TRAINING_EVENT]            # AP 为 0 的关没有 AP 更新
    assert out[1].u32 == ((18,), (0, 10, 1, 0)) and s["items"][str(KEY)]["a"] == 1 and s["qb_entrance"] == {"10": 1}
    assert calls == ["enter", ("prepare", 10), ("run", 10)]


def test_the_old_code_is_only_started_after_everything_that_can_fail_has_worked(monkeypatch):
    def broken(*args):
        raise RuntimeError("拼背包推送出错")
    monkeypatch.setattr(N.B, "change_rpcs", broken)
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    calls = []
    assert execute(s, 10, calls) == []                                          # 路由出错：不应答、不提交
    assert calls == ["enter"] and s["items"][str(KEY)]["a"] == 2 and "qb_entrance" not in s


def test_execute_failure_replies_the_error_changes_nothing_and_starts_nothing():
    s = stage_state()
    calls = []
    out = execute(s, 2, calls)                                                  # 前置关卡没通关
    assert [o.u32 for o in out] == [((18,), (18,))] and out[0].u64 == ((9,),)
    assert calls == ["enter"] and "qb_entrance" not in s and not s["energies"]
    assert [o.u32 for o in execute(stage_state(), 11)] == [((18,), (18,))]      # AP 不够


def test_bridge_hook_marks_the_stage_cleared_only_when_the_old_finish_matched(monkeypatch):
    import types
    from server import legacy_bridge as LB

    class Conn:
        state = {"quickbattle": {"te": 1006, "trigger": 99}}

    def original(conn, tid):
        stage = conn.state.get("quickbattle")
        if not stage or tid != 99:
            return []                                               # 旧函数：不是这一关的战斗，什么都不做
        conn.state.pop("quickbattle")                               # 匹配了会把进行中的那一关清掉
        return [(1, 2)]
    fake = types.SimpleNamespace(after_battle=original)
    persisted = []
    monkeypatch.setitem(sys.modules, "training", fake)
    monkeypatch.setitem(sys.modules, "quests", types.SimpleNamespace(persist=lambda conn: persisted.append(1)))
    LB.install_training()
    conn = Conn()
    assert fake.after_battle(conn, 5) == [] and "training_cleared" not in conn.state     # 别的战斗：不记
    assert fake.after_battle(conn, 99) == [(1, 2)] and conn.state["training_cleared"] == {"1006": 1}
    assert persisted == [1]                                                              # 记完就落盘
    assert fake.after_battle(conn, 99) == []                                             # 已经结算过：不重复记
    free = Conn()
    free.state = {"quickbattle": {"te": 7, "trigger": 0}}                                # 没有触发器的关：旧函数会被任何没触发器的战斗配上，不记
    assert fake.after_battle(free, 99) == [(1, 2)] and "training_cleared" not in free.state and persisted == [1]


def test_every_battle_start_is_preceded_by_the_show_loading_push_that_makes_us_the_room_master(monkeypatch):
    import types
    from server import legacy_bridge as LB
    import rpc_ids as R
    pushes = []

    class Conn:
        def push(self, index, **kw):
            pushes.append((index, kw))
    start = types.SimpleNamespace(calls=0)

    def original(conn):
        start.calls += 1
        pushes.append("201 StartBattle")                           # 原来的开场推送
        return "done"
    fake_battle = types.SimpleNamespace(push_start_battle=original)
    monkeypatch.setitem(sys.modules, "battle", fake_battle)
    LB.install_battle_start()
    assert fake_battle.push_start_battle(Conn()) == "done" and start.calls == 1
    assert pushes == [(R.C_BATTLE, {"uint32": [[229], []], "sint32": [[1]], "strings": [[]]}), "201 StartBattle"]      # 229 [1] 在前：_isRoomMaker = 真
