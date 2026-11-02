# -*- coding: utf-8 -*-
"""剧情战后 SwitchCity 回城门控（2026-10-16，用户报"回城加载出现2次"）。

101 完成 → 客户端自己回街区，服务器不推（防双载）。
101 未完成（序章期）→ 保留旧推法。
异常 → 兜底推（旧行为）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402
import quests as Q   # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}


# P1：101 完成（新手期之后）→ 不推
c = FakeConn({"quests": {"101": {"id": 101, "status": 4, "completed_step": 1,
                                 "pending_step": 0, "pending_step_data": {}}}})
assert B._should_push_switchcity(c) is False, "101 完成后不该再推 SwitchCity"

# P2：101 未完成（序章期）→ 推
c2 = FakeConn({})
assert B._should_push_switchcity(c2) is True, "序章期应保留推送"

# P3：异常兜底 → 推（旧行为）
_old = Q.done


def _boom(conn, qid):
    raise RuntimeError("boom")


Q.done = _boom
try:
    assert B._should_push_switchcity(c) is True, "异常时应兜底为推"
finally:
    Q.done = _old

print("P1 101完成不推 OK")
print("P2 序章期推 OK")
print("P3 异常兜底 OK")
print("ALL OK")
