"""事件和跨日检查：事件登记、同一个事务、每个业务日只发一次、会话层在每个请求前检查。"""
import asyncio
import os
import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import JST, FixedClock                      # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.modules import login                                   # noqa: E402
from server.net import frame as F                                  # noqa: E402
from server.net.rpc import encode_login                            # noqa: E402
from server.net.session import Session                             # noqa: E402

LOGIN = encode_login("Lloyd", b"pass")
from server.save import Store                                      # noqa: E402


def at(day, hour):
    return datetime(2026, 11, day, hour, tzinfo=JST)


def test_unknown_event_names_are_rejected():
    ev = Events()
    with pytest.raises(ValueError):
        ev.on("new_dya", lambda c: None)
    with pytest.raises(ValueError):
        ev.emit("new_dya", None)
    Ctx(FixedClock(at(3, 12)), {}).emit("new_day", day="x", previous=None)      # 没接事件总线：什么都不做


def test_tick_emits_new_day_once_per_business_day():
    ev, seen, session = Events(), [], {}
    ev.on("new_day", lambda c, day, previous: (seen.append((previous, day)), c.put("daily", 0)))

    def tick(when):
        c = Ctx(FixedClock(when), session, events=ev)
        login.tick(c)
        c.commit()

    tick(at(3, 12))
    assert seen == [(None, "2026-11-03")] and session == {"business_day": "2026-11-03", "daily": 0}
    session["daily"] = 5
    tick(at(4, 5))                                                 # 第二天 05:00 还是同一个业务日
    assert len(seen) == 1 and session["daily"] == 5
    tick(at(4, 6))
    assert seen[-1] == ("2026-11-03", "2026-11-04") and session["daily"] == 0     # 订阅者的改动跟着一起提交
    tick(at(4, 6) + timedelta(days=3))                             # 隔了几天：只发一次，previous 是上次记的那天
    assert seen[-1] == ("2026-11-04", "2026-11-07") and len(seen) == 3


def test_failed_subscriber_leaves_the_day_unchanged():
    ev, session = Events(), {"business_day": "2026-11-03"}

    def boom(c, day, previous):
        raise RuntimeError("订阅者出错")

    ev.on("new_day", boom)
    c = Ctx(FixedClock(at(5, 12)), session, events=ev)
    with pytest.raises(RuntimeError):
        login.tick(c)
    assert session == {"business_day": "2026-11-03"}               # 没提交：下一个请求会再试


class Writer:
    closed = False

    def close(self):
        self.closed = True

    def get_extra_info(self, name):
        return ("127.0.0.1", 1)

    def write(self, b):
        pass

    def is_closing(self):
        return False


class Legacy:
    def __init__(self, addr, out):
        self.state, self.lock, self.fed = {}, threading.RLock(), []

    def before(self, rpcs):
        pass

    def after(self):
        pass

    def feed(self, mtype, body):
        self.fed.append(mtype)

    def providers(self):
        return {}

    def after_login(self):
        pass


def test_session_checks_the_day_before_each_request_after_login(tmp_path):
    ev, days = Events(), []
    ev.on("new_day", lambda c, day, previous: days.append(day))
    clock = FixedClock(at(3, 12))
    store = Store(str(tmp_path / "save.json"), ["quests", "business_day"])
    store.save({"quests": {"1": 1}})                               # 没有任务进度的状态不落盘（Store 的保护）

    async def run():
        s = Session(None, Writer(), Router(), clock, lambda *who: store, None, Legacy, login.enter, ev, login.tick)
        s.on_message(F.MSG_RPC, b"")                               # 登录之前的消息：不检查（存档还没读）
        assert days == []
        s.on_message(F.MSG_LOGIN, LOGIN)
        assert days == ["2026-11-03"]
        s.on_message(F.MSG_RPC, b"")
        clock.at = at(4, 7)                                        # 挂着跨了日：下一个请求进来时补上
        s.on_message(F.MSG_RPC, b"")
        s.on_message(F.MSG_RPC, b"")
        return s

    s = asyncio.run(run())
    assert days == ["2026-11-03", "2026-11-04"] and s.legacy.state["business_day"] == "2026-11-04"
    assert store.restore()["business_day"] == "2026-11-04"


def test_session_survives_a_failing_subscriber_and_drops_a_failed_login(tmp_path):
    ev = Events()

    def boom(c, day, previous):
        raise RuntimeError("订阅者出错")

    ev.on("new_day", boom)
    store = Store(str(tmp_path / "save.json"), ["quests", "business_day", "login_times"])
    store.save({"quests": {"1": 1}, "business_day": "2026-11-01"})

    async def run(on_login):
        w = Writer()
        s = Session(None, w, Router(), FixedClock(at(3, 12)), lambda *who: store, None, Legacy, on_login, ev, login.tick)
        s.on_message(F.MSG_LOGIN, LOGIN)
        s.on_message(F.MSG_RPC, b"")
        return s, w

    s, w = asyncio.run(run(login.enter))                           # 跨日出错：照样进游戏，请求照样交给旧实现
    assert not w.closed and s.legacy.fed == [F.MSG_RPC] and s.legacy.state["login_times"]["login"]
    assert store.restore()["business_day"] == "2026-11-01"         # 日期没记：下一个请求再试

    def broken_login(ctx):
        raise RuntimeError("进游戏出错")

    s, w = asyncio.run(run(broken_login))
    assert w.closed                                                # 进不了游戏：断线，客户端不会一直等
