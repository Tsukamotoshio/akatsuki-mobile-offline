# -*- coding: utf-8 -*-
"""quest 104 步2 拒绝出航后重按必须重播确认（2026-11-01 实机）。

D1 带选项确认场景（AVG 20014 含「やめる」尾0）的守卫：允许重按
D2 between(completed=2) 再点 51403 -> 重播 110428（不是 advance_after 跳步）
D3 2 秒内连点 -> 只推一次
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q  # noqa: E402
import rpc_ids as R  # noqa: E402


class FakeConn:
    def __init__(self, st=None):
        self.state = st if st is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def trig_pushes(c):
    return [p for p in c.pushes
            if p[0] == R.C_TRIGGER and p[1] == [[512], [1, 110428]]]


# D0：刚推出去的 3 秒内仍按“场景播放中”忽略（防窗式 AVG 穿透）
c0 = FakeConn({
    "quests": {"104": {"id": 104, "status": 3, "completed_step": 2,
                       "pending_step": 0, "pending_step_data": {}}},
    "quest_scene_guard": {"104": {"step": 2, "ts": time.time() - 0.5,
                                  "tid": 110428, "avg": 20014}},
})
assert Q.on_district_marker(c0, 51403) is True
assert not trig_pushes(c0), c0.pushes
print("D0 OK：3 秒内仍忽略（防重复排队）")

# D1+D2：拒绝后（between completed=2），守卫已过 3 秒 -> 允许重播确认
c = FakeConn({
    "quests": {"104": {"id": 104, "status": 3, "completed_step": 2,
                       "pending_step": 0, "pending_step_data": {}}},
    "quest_scene_guard": {"104": {"step": 2, "ts": time.time() - 5.0,
                                  "tid": 110428, "avg": 20014}},
})
ok = Q.on_district_marker(c, 51403)
assert ok is True, ok
assert len(trig_pushes(c)) == 1, c.pushes
assert c.state["quests"]["104"]["completed_step"] == 2, c.state["quests"]["104"]
assert c.state["quests"]["104"]["pending_step"] == 0
print("D1/D2 OK：拒绝出航后重按 -> 重播确认 110428（不跳步）")

# D3：2 秒内连点只推一次
Q.on_district_marker(c, 51403)
assert len(trig_pushes(c)) == 1, c.pushes
print("D3 OK：连点保护（2 秒内不重复推）")

print("ALL OK")
