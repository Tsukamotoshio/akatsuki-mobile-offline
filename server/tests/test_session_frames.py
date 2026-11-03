"""会话层：新路由的每条输出单独一个帧（客户端每帧只执行第一条 RPC，合进一帧会丢）；登录。"""
import asyncio
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_SESSION, S_STATUS                         # noqa: E402
from server.modules import login, status                           # noqa: E402
from server.net import frame as F                                  # noqa: E402
from server.net.rpc import Rpc, decode_client, encode_rpcs         # noqa: E402
from server.save import Store                                      # noqa: E402
from server.net.session import Session                             # noqa: E402


class Writer:
    def __init__(self):
        self.data = b""

    def get_extra_info(self, name):
        return ("127.0.0.1", 1)

    def write(self, b):
        self.data += b

    def is_closing(self):
        return False


class Legacy:
    def __init__(self, addr, out):
        self.state = {}
        self.healed = False

    def feed(self, mtype, body):
        raise AssertionError("有路由的请求和登录不该交给旧实现")

    def after_login(self):
        assert self.state.get("quests"), "旧实现的存档自愈要在读档之后"
        self.healed = True


def test_each_rpc_in_its_own_frame():
    async def run():
        r = Router()
        status.register(r)
        w = Writer()
        s = Session(None, w, r, FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), None, None, Legacy, login.enter)
        s.on_message(F.MSG_RPC, encode_rpcs([Rpc.make(S_STATUS, u32=[[256]])]))
        await asyncio.sleep(0)                                     # 让排进事件循环的写出执行
        return w.data

    frames = F.FrameDecoder(F.KEY_S2C).feed(asyncio.run(run()))
    assert [len(decode_client(body).rpcs) for _, body in frames] == [1, 1]     # 片数头、数据片各一帧


def test_login_restores_save_then_establishes_session(tmp_path):
    store = Store(str(tmp_path / "save.json"), ["quests", "login_times"])
    store.save({"quests": {"1": 1}, "login_times": {"first": 100, "last": 200, "login": 300}, "junk": 1})

    async def run():
        w = Writer()
        s = Session(None, w, Router(), FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), store, None, Legacy,
                    login.enter)
        s.on_message(F.MSG_LOGIN, b"")
        await asyncio.sleep(0)
        return s, w.data

    s, data = asyncio.run(run())
    frames = F.FrameDecoder(F.KEY_S2C).feed(data)
    assert [t for t, _ in frames] == [F.MSG_LOGIN, F.MSG_RPC]
    established = decode_client(frames[1][1]).rpcs[0]
    assert established.index == C_SESSION and established.u32[0] == (1,)
    now = int(datetime(2026, 11, 4, tzinfo=timezone.utc).timestamp())
    assert s.legacy.healed and "junk" not in s.legacy.state
    assert s.legacy.state["login_times"] == {"first": 100, "last": 300, "login": now}
    assert store.load()["login_times"]["login"] == now                    # 登录时间落盘


def test_new_save_starts_empty(tmp_path):
    assert Store(str(tmp_path / "none.json"), ["quests"]).restore() == {}
    assert login.stamp({}, 50) == {"first": 50, "last": 0, "login": 50}


def test_corrupt_save_rejects_login(tmp_path):
    path = tmp_path / "save.json"
    path.write_text("{", encoding="utf-8")

    async def run():
        w = Writer()
        s = Session(None, w, Router(), None, Store(str(path), ["quests"]), None, Legacy, login.enter)
        s.on_message(F.MSG_LOGIN, b"")
        await asyncio.sleep(0)
        return s, w.data

    s, data = asyncio.run(run())
    frames = F.FrameDecoder(F.KEY_S2C).feed(data)
    assert len(frames) == 1 and frames[0][0] == F.MSG_LOGIN and not s.legacy.healed
    assert path.read_text(encoding="utf-8") == "{"                       # 坏档原样留着
