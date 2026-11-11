"""新手嘉年华骨架：同步、开始（只记第一次）、领取回错误；请求号原样带回。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BEGINNER_CARNIVAL, S_BEGINNER_CARNIVAL    # noqa: E402
from server.modules import beginner_carnival as N                  # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402

T0 = datetime(2026, 11, 11, 3, 0, tzinfo=timezone.utc)


def test_sync_start_once_and_receive_fails_cleanly():
    r, session = Router(), {}
    N.register(r)
    call = lambda cmd, at=T0, ints=(): r.dispatch(
        Ctx(FixedClock(at), session), Rpc.make(S_BEGINNER_CARNIVAL, u32=[[cmd], list(ints)], u64=[[283]]))
    [s] = call(N.SYNC)
    assert s.index == C_BEGINNER_CARNIVAL and s.u32 == ((17,), (0,)) and s.u64 == ((283,),)
    assert json.loads(s.strs[0][0]) == {"start_time": 0, "remain_time": 0, "received_table": {}}
    assert not session.get("beginner_carnival")                     # 只是同步不产生存档内容
    [s] = call(N.START)
    assert s.u32 == ((19,), (0,)) and json.loads(s.strs[0][0])["start_time"] == int(T0.timestamp())
    [s] = call(N.START, at=T0 + timedelta(days=2))                  # 再发开始：时间不变
    assert json.loads(s.strs[0][0])["start_time"] == int(T0.timestamp()) == session["beginner_carnival"]["start"]
    assert json.loads(call(N.SYNC)[0].strs[0][0])["start_time"] == int(T0.timestamp())
    [s] = call(N.RECEIVE, ints=[101])
    assert s.u32 == ((18,), (18, 101, 0)) and s.u64 == ((283,),)
