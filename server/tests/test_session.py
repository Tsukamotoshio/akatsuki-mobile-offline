"""会话模块：心跳应答原样带回请求的 id。"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_SESSION, S_SESSION                        # noqa: E402
from server.modules import session                                 # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402


def test_heartbeat():
    r = Router()
    session.register(r)
    ctx = Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), {})
    assert r.dispatch(ctx, Rpc.make(S_SESSION, u32=[[16], [0]], u64=[[544]])) == [
        Rpc.make(C_SESSION, u32=[[17], []], u64=[[544]], strs=[[]])]
