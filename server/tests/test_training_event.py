"""训练活动（services/training_event 和 modules/training_event）：同步的五个字典、通关记账、同步路由先做旧实现进面板的几件事再应答。不依赖游戏数据。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_TRAINING_EVENT, S_TRAINING_EVENT        # noqa: E402
from server.modules import training_event as N                    # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import training_event as TE                  # noqa: E402

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone(timedelta(hours=9)))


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


def test_sync_route_replies_with_the_request_id_and_the_five_dictionaries():
    s = {"training_cleared": {"5": 1}, "qb_entrance": {"6": 3}}
    [out] = call(s)
    assert out.index == C_TRAINING_EVENT and out.u32 == ((17,), (0, 0)) and out.u64 == ((7,),)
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
    assert [o.u32 for o in out] == [((17,), (0, 0))]


def test_tutorial_runs_after_the_reply_is_queued():
    ran = []
    out = call({}, tutorial=lambda: ran.append(1))
    assert ran == [1] and len(out) == 1


def test_only_sync_is_taken_over():
    router = Router()
    N.register(router)
    assert [c for i, c in router.routes() if i == S_TRAINING_EVENT] == [1]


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
