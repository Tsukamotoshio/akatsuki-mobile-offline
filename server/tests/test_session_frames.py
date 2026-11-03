"""会话层：新路由的每条输出单独一个帧（客户端每帧只执行第一条 RPC，合进一帧会丢）。"""
import asyncio
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import S_STATUS                                    # noqa: E402
from server.modules import status                                  # noqa: E402
from server.net import frame as F                                  # noqa: E402
from server.net.rpc import Rpc, decode_client, encode_rpcs         # noqa: E402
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

    def feed(self, mtype, body):
        raise AssertionError("有路由的请求不该交给旧实现")


def test_each_rpc_in_its_own_frame():
    async def run():
        r = Router()
        status.register(r)
        w = Writer()
        s = Session(None, w, r, FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), None, None, Legacy)
        s.on_message(F.MSG_RPC, encode_rpcs([Rpc.make(S_STATUS, u32=[[256]])]))
        await asyncio.sleep(0)                                     # 让排进事件循环的写出执行
        return w.data

    frames = F.FrameDecoder(F.KEY_S2C).feed(asyncio.run(run()))
    assert [len(decode_client(body).rpcs) for _, body in frames] == [1, 1]     # 片数头、数据片各一帧
