"""状态模块和 DataSegment 分片。"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core import context                                   # noqa: E402
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_STATUS, S_STATUS                          # noqa: E402
from server.modules import status                                  # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402


def ctx():
    return Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), {})


def test_status_sync():
    r = Router()
    status.register(r)
    assert r.dispatch(ctx(), Rpc.make(S_STATUS, u32=[[256]])) == [
        Rpc.make(C_STATUS, u32=[[512], []], strs=[["1"]]),
        Rpc.make(C_STATUS, u32=[[512], []], strs=[['{"pools":{}}']])]


def test_segment_splits_on_char_boundary(monkeypatch):
    monkeypatch.setattr(context, "SEGMENT", 5)
    c = ctx()
    c.send_segment(7, 512, "ab日本c")                                # 日、本各 3 字节
    assert [r.strs[0][0] for r in c.out] == ["2", "ab日", "本c"]
    c = ctx()
    c.send_segment(7, 512, "abcd😀")                               # 4 字节字符跨在边界上
    assert [r.strs[0][0] for r in c.out] == ["2", "abcd", "😀"]
    c = ctx()
    c.send_segment(7, 512, "abcde")                                # 正好一片
    assert [r.strs[0][0] for r in c.out] == ["1", "abcde"]
    c = ctx()
    c.send_segment(7, 512, "")
    assert [r.strs[0][0] for r in c.out] == ["1", ""]
