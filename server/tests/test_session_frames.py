"""会话层：新路由的每条输出单独一个帧（客户端每帧只执行第一条 RPC，合进一帧会丢）；登录。"""
import asyncio
import time
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx, uid_of                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.ids import C_SESSION, S_STATUS                         # noqa: E402
from server.modules import login, status                           # noqa: E402
from server.net import frame as F                                  # noqa: E402
from server.net.rpc import Rpc, decode_client, encode_login, encode_login_reply, encode_rpcs   # noqa: E402
from server.save import Store                                      # noqa: E402
from server.net.session import LOCK, Session                             # noqa: E402
from server.accounts import Refused                                # noqa: E402

LOGIN = encode_login("Lloyd", b"pass")


class Writer:
    def __init__(self):
        self.data = b""

    def get_extra_info(self, name):
        return ("127.0.0.1", 1)

    def write(self, b):
        self.data += b

    def is_closing(self):
        return False


def test_each_rpc_in_its_own_frame():
    async def run():
        r = Router()
        status.register(r)
        w = Writer()
        s = Session(None, w, r, FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), None, None, login.enter)
        s.on_message(F.MSG_RPC, encode_rpcs([Rpc.make(S_STATUS, u32=[[256]])]))
        await asyncio.sleep(0)                                     # 让排进事件循环的写出执行
        return w.data

    frames = F.FrameDecoder(F.KEY_S2C).feed(asyncio.run(run()))
    assert [len(decode_client(body).rpcs) for _, body in frames] == [1, 1]     # 片数头、数据片各一帧


def test_mira_spent_by_a_request_is_reported():
    spent, r = [], Router()

    events = Events()
    events.on("count", lambda ctx, what, best=None: spent.append(what))

    @r.route(S_STATUS, 999)
    def change(ctx, rpc):
        ctx.put("currencies", {"16": [rpc.u32[1][0], 0]})

    async def run():
        s = Session(None, Writer(), r, FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), None, None, login.enter, events)
        s.state["currencies"] = {"16": [500, 0]}
        for left in (380, 380, 900):                               # 花了 120、没变、得了 520
            s.on_message(F.MSG_RPC, encode_rpcs([Rpc.make(S_STATUS, u32=[[999], [left]])]))

    asyncio.run(run())
    assert spent == [{"mira_spent": 120}]


def test_login_restores_save_then_establishes_session(tmp_path):
    store = Store(str(tmp_path / "save.json"), ["quests", "login_times"])
    store.save({"quests": {"1": 1}, "login_times": {"first": 100, "last": 200, "login": 300}, "junk": 1})

    async def run():
        w = Writer()
        s = Session(None, w, Router(), FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), lambda *who: store, None, login.enter)
        s.on_message(F.MSG_LOGIN, LOGIN)
        await asyncio.sleep(0)
        return s, w.data

    s, data = asyncio.run(run())
    frames = F.FrameDecoder(F.KEY_S2C).feed(data)
    assert [t for t, _ in frames] == [F.MSG_LOGIN, F.MSG_RPC]
    established = decode_client(frames[1][1]).rpcs[0]
    assert established.index == C_SESSION and established.u32[0] == (1,)
    now = int(datetime(2026, 11, 4, tzinfo=timezone.utc).timestamp())
    assert "junk" not in s.state
    assert s.state["login_times"] == {"first": 100, "last": 300, "login": now}
    assert store.load()["login_times"]["login"] == now                    # 登录时间落盘


def test_login_tells_the_session_which_account_it_is(tmp_path):
    store = Store(str(tmp_path / "save.json"), ["quests"])
    store.number, seen, events = 2, [], Events()
    events.on("login", lambda ctx: seen.append(uid_of(ctx.session)))

    async def run():
        s = Session(None, Writer(), Router(), FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), lambda *who: store, None, login.enter, events)
        s.on_message(F.MSG_LOGIN, LOGIN)

    asyncio.run(run())
    assert seen == ["uid-local-2"]


def test_new_save_starts_empty(tmp_path):
    assert Store(str(tmp_path / "none.json"), ["quests"]).restore() == {}
    assert login.stamp({}, 50) == {"first": 50, "last": 0, "login": 50}


def test_wrong_password_can_be_retried_on_the_same_connection(tmp_path):
    asked, store = [], Store(str(tmp_path / "save.json"), ["quests"])
    store.save({"quests": {"1": 1}})

    def open_save(name, password):
        asked.append((name, password))
        if password != b"pass":
            raise Refused("密码不对")
        return store

    async def run():
        w = Writer()
        w.close = lambda: setattr(w, "closed", True)
        s = Session(None, w, Router(), FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), open_save, None, login.enter)
        s.on_message(F.MSG_LOGIN, b"")                                        # 没带用户名
        s.on_message(F.MSG_LOGIN, encode_login("Lloyd", b"nope"))
        await asyncio.sleep(0)
        refused, early = w.data, s._store
        s.on_message(F.MSG_LOGIN, LOGIN)
        assert not hasattr(w, "closed") and s._store is store
        s.on_message(F.MSG_LOGIN, LOGIN)                                      # 已经登录了：断线，不在旧状态上再装一份
        return refused, early, w.closed

    refused, early, closed = asyncio.run(run())
    assert F.FrameDecoder(F.KEY_S2C).feed(refused) == [(F.MSG_LOGIN, encode_login_reply(False, 16))] * 2
    assert early is None and closed and asked == [("Lloyd", b"nope"), ("Lloyd", b"pass")]


def test_a_new_login_retires_the_old_connection_of_the_same_account(tmp_path):
    store = Store(str(tmp_path / "save.json"), ["quests"])
    store.save({"quests": {"1": 1}})

    async def run():
        sessions = []
        for _ in range(2):
            w = Writer()
            w.close = lambda w=w: setattr(w, "closed", True)
            sessions.append(Session(None, w, Router(), FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), lambda *who: store, None, login.enter))
            sessions[-1].on_message(F.MSG_LOGIN, LOGIN)
        return sessions

    old, new = asyncio.run(run())
    assert old._store is None and old._writer.closed
    assert new._store is store and store.owner is new and not hasattr(new._writer, "closed")


def test_corrupt_save_rejects_login(tmp_path):
    path = tmp_path / "save.json"
    path.write_text("{", encoding="utf-8")

    async def run():
        w = Writer()
        s = Session(None, w, Router(), None, lambda *who: Store(str(path), ["quests"]), None, login.enter)
        s.on_message(F.MSG_LOGIN, LOGIN)
        await asyncio.sleep(0)
        return s, w.data

    s, data = asyncio.run(run())
    frames = F.FrameDecoder(F.KEY_S2C).feed(data)
    assert len(frames) == 1 and frames[0][0] == F.MSG_LOGIN and s._store is None and s.state == {}
    assert path.read_text(encoding="utf-8") == "{"                       # 坏档原样留着


def test_a_timer_waits_for_the_request_in_progress():
    """请求处理中途定时器到点：等请求提交完再改，两边的修改都在。"""
    r, fired = Router(), []

    def late(ctx):
        ctx.put("items", {**ctx.state("items", {}), "timer": 1})
        fired.append(1)

    @r.route(S_STATUS, 999)
    def slow(ctx, rpc):
        items = ctx.state("items", {})
        s.timer(0.02, late)
        time.sleep(0.1)
        assert not fired
        ctx.put("items", {**items, "request": 1})

    async def run():
        nonlocal s
        s = Session(None, Writer(), r, FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), None, None, login.enter)
        s._store = SimpleNamespace(keys=(), save=lambda state: None)
        s.on_message(F.MSG_RPC, encode_rpcs([Rpc.make(S_STATUS, u32=[[999]])]))
        while not fired:
            await asyncio.sleep(0.01)

    s = None
    asyncio.run(asyncio.wait_for(run(), 5))
    assert s.state["items"] == {"request": 1, "timer": 1}


def test_a_request_nobody_handles_is_logged_and_the_rest_still_runs(caplog):
    r = Router()
    status.register(r)

    async def run():
        w = Writer()
        s = Session(None, w, r, FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), None, None, login.enter)
        s.on_message(F.MSG_RPC, encode_rpcs([Rpc.make(S_STATUS, u32=[[999]]), Rpc.make(S_STATUS, u32=[[256]])]))
        await asyncio.sleep(0)
        return w.data
    assert len(F.FrameDecoder(F.KEY_S2C).feed(asyncio.run(run()))) == 2 and "没有处理的请求" in caplog.text


def test_after_runs_once_per_key_and_not_when_the_player_has_left():
    ran = []

    async def run():
        s = Session(None, Writer(), Router(), FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), None, None, login.enter)
        s._store = SimpleNamespace(keys=(), save=lambda state: None)

        def ask(ctx):
            ctx.after(0.05, lambda ctx: ran.append("old"), key="k")
            ctx.after(0.05, lambda ctx: ran.append("new"), key="k")
            ctx.after(0, lambda ctx: ctx.put("done", True))
            ctx.after(0.15, lambda ctx: ran.append("gone"))
        s._run(ask)
        await asyncio.sleep(0.1)
        s._closed = True
        await asyncio.sleep(0.1)
        return s.state
    assert asyncio.run(run()) == {"done": True} and ran == ["new"]


def test_after_is_forgotten_when_the_request_fails():
    r, started = Router(), []

    @r.route(S_STATUS, 999)
    def broken(ctx, rpc):
        ctx.after(1, print)
        raise ValueError

    ctx = Ctx(None, {}, timer=lambda *args: started.append(args))
    r.dispatch(ctx, Rpc.make(S_STATUS, u32=[[999]]))
    ctx.run_later()
    assert not started


def test_a_failed_attempt_leaves_the_rest_of_the_request_alone():
    ctx = Ctx(None, {"bag": {"a": 1}})
    ctx.state("bag")["a"] = 2

    def broken():
        ctx.state("bag")["a"] = 3
        ctx.put("more", 1)
        ctx.send(C_SESSION)
        raise ValueError
    assert ctx.attempt("坏的", broken) is None and ctx.attempt("好的", lambda n: n + 1, 1) == 2
    ctx.commit()
    assert ctx.session == {"bag": {"a": 2}} and not ctx.out


def test_a_timer_replaced_while_it_waits_for_the_lock_does_not_run():
    ran = []

    async def run():
        s = Session(None, Writer(), Router(), FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), None, None, login.enter)
        s._store = SimpleNamespace(keys=(), save=lambda state: None)
        with LOCK:
            s.timer(0, lambda ctx: ran.append("old"), "k")
            await asyncio.sleep(0.05)                              # 到点了，在等锁
            s.timer(0.05, lambda ctx: ran.append("new"), "k")
        await asyncio.sleep(0.15)
    asyncio.run(run())
    assert ran == ["new"]
