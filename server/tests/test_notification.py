"""通知：手游协议（Sync=1 / Add=2 / Remove=3 / Read=4，应答 17 / Update 18）。"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_NOTIFICATION, S_NOTIFICATION              # noqa: E402
from server.modules import notification as N                       # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402

NOW = datetime(2026, 11, 3, tzinfo=timezone.utc)
T = int(NOW.timestamp())


def run(session, cmd, ints=None, text=None, rid=7):
    r = Router()
    N.register(r)
    u32 = [[cmd], list(ints)] if ints is not None else [[cmd]]           # Read 请求不带 u32 参数表
    q = Rpc.make(S_NOTIFICATION, u32=u32, u64=[[rid]], strs=[[text]] if text is not None else [[]])
    out = r.dispatch(Ctx(FixedClock(NOW), session), q)
    assert len(out) == 1 and out[0].index == C_NOTIFICATION and out[0].u64 == ((rid,),)
    return out[0].u32[0][0], json.loads(out[0].strs[0][0])


def test_requests():
    s = {"notifications": {"5203001": {"read": 0, "time": 100}}, "quests": {"1": 1}}
    assert run(s, 1) == (17, [{"id": 5203001, "read": 0, "time": 100}]) and s[N.SYNCED]
    assert run(s, 2, [5203002]) == (18, [{"type": 1, "id": 5203002, "value": T}])
    assert run(s, 2, [5203002]) == (18, [])                         # 已有：不算新增
    assert run(s, 4, text="5203001, 5203002") == (18, [{"type": 3, "id": 5203001, "value": T},
                                                       {"type": 3, "id": 5203002, "value": T}])
    assert run(s, 3, [5203001]) == (18, [{"type": 2, "id": 5203001, "value": 0}])
    assert s["notifications"] == {"5203002": {"read": 1, "time": T}}


def test_read_skips_ids_that_are_not_plain_numbers():
    s = {"notifications": {"5203001": {"read": 0, "time": 100}}}
    assert run(s, 4, text="x, ², [], 5203001") == (18, [{"type": 3, "id": 5203001, "value": T}])     # 修之前：int("x") 抛异常，不回包
