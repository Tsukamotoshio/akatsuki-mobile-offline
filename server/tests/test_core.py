"""core/ 的测试：路由、错误边界、业务日。"""
import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import JST, FixedClock, business_day        # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router, command                   # noqa: E402
from server.core.errors import GameError                           # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402

MOD, REPLY = 100, 101


def ctx():
    return Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), {})


def test_command_from_u32_or_s32():
    assert command(Rpc.make(MOD, u32=[[263], [2]])) == 263
    assert command(Rpc.make(MOD, s32=[[257]])) == 257              # 商城这类命令号在 sint32
    assert command(Rpc.make(MOD)) is None


def test_duplicate_route_raises():
    r = Router()
    r.route(MOD, 1)(lambda c, q: None)
    with pytest.raises(ValueError):
        r.route(MOD, 1)(lambda c, q: None)


def test_dispatch_outcomes(caplog):
    r = Router()

    @r.route(MOD, 1)
    def ok(c, q):
        c.send(REPLY, u32=[[1], [q.u32[1][0] * 2]])

    @r.route(MOD, 2)
    def refused(c, q):
        c.send(REPLY, u32=[[2], [0]])                              # 失败前排的消息不发
        raise GameError("不够", Rpc.make(REPLY, u32=[[2], [9]]))

    @r.route(MOD, 3)
    def broken(c, q):
        c.send(REPLY, u32=[[3]])
        return 1 // 0

    assert r.handles(Rpc.make(MOD, u32=[[1]])) and not r.handles(Rpc.make(MOD, u32=[[4]]))
    assert r.dispatch(ctx(), Rpc.make(MOD, u32=[[1], [21]])) == [Rpc.make(REPLY, u32=[[1], [42]])]
    assert r.dispatch(ctx(), Rpc.make(MOD, u32=[[2]])) == [Rpc.make(REPLY, u32=[[2], [9]])]
    assert r.dispatch(ctx(), Rpc.make(MOD, u32=[[3]])) == []
    assert "ZeroDivisionError" in caplog.text                       # 预期外的异常记下调用栈


def test_business_day_turns_at_jst_six():
    assert str(business_day(datetime(2026, 11, 3, 5, 59, tzinfo=JST))) == "2026-11-02"
    assert str(business_day(datetime(2026, 11, 3, 6, 0, tzinfo=JST))) == "2026-11-03"
    assert str(business_day(datetime(2026, 11, 2, 21, 0, tzinfo=timezone.utc))) == "2026-11-03"   # = JST 06:00


def test_deferred_messages_are_built_after_the_commit_in_order(caplog):
    r, session = Router(), {"n": 1}

    @r.route(MOD, 5)
    def handler(c, q):
        c.send(REPLY, u32=[[1], []])
        c.put("n", 2)
        c.defer(lambda: [(REPLY, [[2], [c.session["n"]]], [])])         # 提交之后才拼：看到的是新状态
        c.defer(lambda: 1 / 0)                                          # 拼不出来：只丢它自己
        c.defer(lambda: [])
        c.send(REPLY, u32=[[3], []])

    out = r.dispatch(Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), session), Rpc.make(MOD, u32=[[5], []]))
    assert [m.u32[0][0] for m in out] == [1, 2, 3] and out[1].u32[1] == (2,) and session["n"] == 2
    assert "拼不出来" in caplog.text


def test_work_copy_refuses_undeclared_keys_and_writes_back_only_declared_ones():
    from server.core.context import UndeclaredKey
    session = {"items": {"1": 2}, "quests": {"9": 1}, "other": 5}
    ctx = Ctx(None, session)
    work = ctx.work(("items", "role_lv"), read=("quests",))
    work["items"]["1"] = 3
    work.setdefault("role_lv", {})["u"] = 1
    assert work.get("quests") == {"9": 1} and session["items"] == {"1": 2}                # 深拷贝：会话没被动到
    for bad in (lambda: work.get("other"), lambda: work["other"], lambda: work.setdefault("new", 1), lambda: "other" in work,
                lambda: work.__setitem__("other", 1), lambda: work.pop("other", None)):
        with pytest.raises(UndeclaredKey):
            bad()
    ctx.put_work(work)
    ctx.commit()
    assert session == {"items": {"1": 3}, "role_lv": {"u": 1}, "quests": {"9": 1}, "other": 5}


def test_a_failing_subscriber_only_loses_its_own_part(caplog):
    from server.core.events import Events
    events, session = Events(), {"n": 1, "list": [1]}
    held = []

    def broken(ctx):
        held[0].append(9)
        ctx.put("n", 5)
        ctx.put("extra", 1)
        ctx.send(MOD, u32=[[9], []])
        ctx.after(1, None)
        raise ValueError
    events.on("login", broken)
    events.on("login", lambda ctx: ctx.put("n", ctx.state("n") + 1))
    timers = []
    ctx = Ctx(None, session, events=events, timer=lambda *args: timers.append(args))
    held.append(ctx.state("list"))
    kept = ctx.state("n")
    ctx.emit_each("login")
    ctx.commit()
    ctx.run_later()
    assert kept == 1 and session == {"n": 2, "list": [1]} and not ctx.out and not timers and "出错" in caplog.text


def test_what_a_failure_did_not_touch_stays_the_same_object():
    ctx = Ctx(None, {"mine": [1]})
    mine = ctx.state("mine")
    ctx.attempt("", lambda: 1 / 0)
    mine.append(2)
    ctx.commit()
    assert ctx.session["mine"] == [1, 2]


def test_reading_a_missing_key_does_not_hide_later_defaults():
    ctx = Ctx(None, {})
    assert ctx.state("quests") is None
    assert ctx.state("quests", {}) == {}
    ctx = Ctx(None, {})
    ctx.state("items")
    assert ctx.work(("items",)).get("items", {}) == {}
