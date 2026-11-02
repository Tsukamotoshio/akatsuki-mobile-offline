# -*- coding: utf-8 -*-
"""465 導力灯の交換作業：步1 必须先播 AVG 22387 再进战斗，战后补 AVG 22388。

2026-10-20 实报"第一步没有播剧情"：旧逻辑点 146502 直接把 check
146506（战后 AVG 22388 + 步2）火了，战前 50113/AVG 22387 和 60456 战斗
整段被跳过。这里锁住正确链路。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D      # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, qstate):
        self.state = {"quests": qstate}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


qstate = {"465": {"id": 465, "status": 3, "completed_step": 0,
                  "pending_step": 1, "pending_step_data": {}}}
c = FakeConn(qstate)
fired = []
orig = D.fire_trigger
D.fire_trigger = lambda conn, tid, *a, **k: fired.append(int(tid))
try:
    # 点公都前通り光点：只播战前 AVG 50113，步骤保持 pending1
    assert Q.on_district_marker(c, 146502) is True
    assert fired == [50113], fired
    assert Q.pending_of(c, 465) == 1, "465 应保持第 1 步（等战斗）"
    print("Q465a OK：光点 146502 -> 50113/AVG 22387，未完成步骤")

    # 战斗 60456 胜利 -> 战后 check 146506（AVG 22388 + 步2）
    fired.clear()
    ret = Q.after_story_battle(c, 60456)
    assert fired == [146506], fired
    assert ret == [(465, 146506)], ret
    print("Q465b OK：战斗 60456 胜利 -> 146506/AVG 22388")
finally:
    D.fire_trigger = orig

print("ALL OK")
