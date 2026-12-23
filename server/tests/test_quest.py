"""任务状态机（services/quest）：接取、步骤（没有检查触发器的当场完成）、检查触发器满足、報告 / 触发器完成、放弃、重置、同步内容。
不依赖游戏数据，表是假的。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from datetime import datetime, timezone                            # noqa: E402
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.ids import C_QUEST                                     # noqa: E402
from server.modules import quest as N                              # noqa: E402
from server.services import quest as Q                             # noqa: E402

ITEM = 700


def quest(qid, steps, checks=(), qualify=0, reward=0):
    return {"_id": qid, "_type": 1, "_stepCount": steps, "_triggerOnQualify": qualify, "_triggerOnReward": reward, "_dateCycle": 0,
            "_stepTriggersOnCheck": list(checks) + [0] * (20 - len(checks))}


ITEMS_OFF = {"_cItem%d%s" % (n, k): 0 for n in (1, 2, 3) for k in ("Id", "Cmp", "Val", "Backpack")}
TABLES = {
    "quest": {q["_id"]: q for q in (
        quest(1, 3, reward=500),                        # 三步，都没有检查触发器
        quest(2, 2, checks=(900,)),                     # 第 1 步要持有道具
        quest(3, 1, qualify=900),                       # 接取条件：持有道具
        quest(4, 1, checks=(900,), reward=501),         # 一步、有检查（训练任务那种）
        {**quest(5, 1), "_type": 16, "_dateCycle": 1440}, {**quest(6, 2), "_type": 16, "_dateCycle": 1440},
        {**quest(7, 1), "_type": 33, "_dateCycle": 1440}, {**quest(8, 1), "_type": 33, "_dateCycle": 43200},
    )},
    "trigger": {900: {**ITEMS_OFF, "_cItemEnabled": True, "_cItem1Id": ITEM, "_cItem1Cmp": 1, "_cItem1Val": 1, "_id": 900}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


class View:
    def __init__(self, s, items=0, closed=()):
        self.s, self.items, self.closed = s, items, closed

    def quest(self, qid):
        return Q.get(self.s, qid)

    def quest_closed(self, qid):
        return qid in self.closed

    def item_count(self, iid, backpack=0):
        return self.items if iid == ITEM else 0


D = Design()


def test_start_runs_through_steps_without_check_triggers():
    s = {}
    events = Q.start(D, s, 1, View(s))
    assert events == [(Q.START, 1), (Q.COMPLETE_STEP, 1, 1)]
    assert Q.get(s, 1) == {"id": 1, "status": Q.PENDING, "completed_step": 1, "pending_step": 0, "pending_step_data": {}}


def test_start_waits_on_a_check_trigger_until_it_is_met():
    s = {}
    assert Q.start(D, s, 2, View(s)) == [(Q.START, 2)]
    assert Q.get(s, 2)["pending_step"] == 1
    assert Q.due_steps(D, s, View(s, items=0)) == []
    assert Q.due_steps(D, s, View(s, items=1)) == [(2, 1, 900)]


def test_start_is_refused_when_not_startable():
    s = {}
    with pytest.raises(Q.Refused) as e:
        Q.start(D, s, 3, View(s, items=0))                # 接取条件不满足
    assert e.value.errno == Q.START_ERROR
    with pytest.raises(Q.Refused):
        Q.start(D, s, 1, View(s, closed=(1,)))           # 期限外
    with pytest.raises(Q.Refused):
        Q.start(D, s, 99, View(s))                        # 表里没有
    assert s == {}
    Q.start(D, s, 1, View(s))
    with pytest.raises(Q.Refused):
        Q.start(D, s, 1, View(s))                         # 已经接了


def test_trigger_start_skips_qualify_but_never_restarts():
    s = {}
    assert Q.start_by_trigger(D, s, 3) == [(Q.START, 3), (Q.COMPLETE_STEP, 3, 1)]
    assert Q.start_by_trigger(D, s, 3) == []


def test_start_step_and_last_step_complete_on_the_spot_without_checks():
    s = {}
    Q.start(D, s, 1, View(s))
    assert Q.start_step(D, s, 1, 2) == [(Q.START_STEP, 1, 2), (Q.COMPLETE_STEP, 1, 2)]
    assert Q.start_step(D, s, 1, 3) == [(Q.START_STEP, 1, 3), (Q.COMPLETE_STEP, 1, 3)]
    assert Q.all_steps_done(D, Q.get(s, 1))


def test_start_step_ignores_finished_quests_and_bad_steps_and_starts_missing_ones():
    s = {}
    assert Q.start_step(D, s, 1, 4) == []
    assert Q.start_step(D, s, 2, 1) == [(Q.START, 2), (Q.START_STEP, 2, 1)]
    Q.complete_by_trigger(D, s, 1)
    assert Q.start_step(D, s, 1, 2) == []
    assert Q.get(s, 1)["status"] == Q.COMPLETED


def test_report_needs_all_steps_and_returns_the_reward_trigger():
    s = {}
    Q.start(D, s, 1, View(s))
    with pytest.raises(Q.Refused) as e:
        Q.report(D, s, 1)
    assert e.value.errno == Q.COMPLETE_ERROR
    Q.start_step(D, s, 1, 3)
    events, reward = Q.report(D, s, 1)
    assert events == [(Q.COMPLETE, 1)] and reward == 500
    assert Q.get(s, 1)["status"] == Q.COMPLETED
    with pytest.raises(Q.Refused):
        Q.report(D, s, 1)                                # 不能领两次


def test_trigger_complete_ignores_steps_once():
    s = {}
    Q.start(D, s, 4, View(s))
    events, reward = Q.complete_by_trigger(D, s, 4)
    assert events == [(Q.COMPLETE_STEP, 4, 1), (Q.COMPLETE, 4)] and reward == 501
    assert Q.get(s, 4)["completed_step"] == 1 and Q.get(s, 4)["pending_step"] == 0
    assert Q.complete_by_trigger(D, s, 4) == ([], 0)


def test_trigger_complete_of_an_unstarted_quest_creates_it_on_the_client_first():
    s = {}
    events, reward = Q.complete_by_trigger(D, s, 1)
    assert events == [(Q.START, 1), (Q.COMPLETE_STEP, 1, 3), (Q.COMPLETE, 1)] and reward == 500
    assert Q.get(s, 1)["status"] == Q.COMPLETED


def test_old_entries_missing_step_keys_still_work():
    s = {"quests": {"1": {"id": 1, "status": 3, "pending_step": 0}}}
    assert not Q.all_steps_done(D, Q.get(s, 1))
    events, _ = Q.complete_by_trigger(D, s, 1)
    assert events == [(Q.COMPLETE_STEP, 1, 3), (Q.COMPLETE, 1)]


def test_abort_only_pending_and_reset_removes():
    s = {}
    with pytest.raises(Q.Refused) as e:
        Q.abort(s, 2)
    assert e.value.errno == Q.ABORT_ERROR
    Q.start(D, s, 2, View(s))
    assert Q.abort(s, 2) == [(Q.ABORT, 2)] and Q.get(s, 2) is None
    Q.complete_by_trigger(D, s, 1)
    assert Q.abort_by_trigger(s, 1) == []
    assert Q.reset(s, 1) == [(Q.RESET, 1)] and Q.get(s, 1) is None
    assert Q.reset(s, 1) == []


def test_due_steps_only_looks_at_pending_steps():
    s = {}
    Q.start(D, s, 2, View(s))
    Q.complete_step(s, 2, 1)
    assert Q.due_steps(D, s, View(s, items=1)) == []


def test_sync_data_is_the_saved_quests_and_old_saves_load():
    old = {"quests": {"101": {"id": 101, "status": 4, "completed_step": 1, "pending_step": 0, "pending_step_data": {}}}}
    assert Q.sync_data(old) == old
    assert Q.sync_data({}) == {"quests": {}}


def test_refused_calls_leave_the_save_alone():
    s = {"quests": {"2": {"id": 2, "status": 3, "completed_step": 0, "pending_step": 1, "pending_step_data": {}}}}
    before = {k: dict(v) for k, v in s["quests"].items()}
    with pytest.raises(Q.Refused):
        Q.report(D, s, 2)
    assert s["quests"] == before


def test_new_day_starts_the_daily_quests_over():
    s = {"quests": {str(q): {"id": q, "status": st, "completed_step": 0, "pending_step": 0} for q, st in ((1, 4), (5, 4), (6, 3), (7, 4), (8, 4), (42999, 4))}}
    ctx = Ctx(FixedClock(datetime(2026, 12, 23, tzinfo=timezone.utc)), s, design=D)
    N.new_day(ctx, day="2026-12-23", previous="2026-12-22")
    ctx.commit()
    assert [(r.index, *r.u32) for r in ctx.out] == [(C_QUEST, (517,), (5,)), (C_QUEST, (517,), (6,))]
    assert set(s["quests"]) == {"1", "7", "8", "42999"}
    assert Q.start_step(D, s, 6, 2) == [] and "6" not in s["quests"]        # 换日前就在播的剧情，尾巴上的触发器晚到
    assert Q.start_step(D, s, 6, 1)[0] == (Q.START, 6)


def test_server_side_markers_are_added_once():
    book = Q.marked({"101": {"id": 101}})
    assert book["42999"]["status"] == Q.COMPLETED and book["101"] == {"id": 101} and Q.marked(book) == book
