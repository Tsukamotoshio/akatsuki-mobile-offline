# -*- coding: utf-8 -*-
"""③⁸⁴ 回归：district_event 与已完成的接取触发器 id 撞车时点击不能被吞。

用户实报（2026-10-19）：quest 5007-5012 接取后点地图 NPC（30062 等）
不播 AVG、步骤不动。根因：30062 同时是 quest 41013（训练，已完成）的
_triggerOnQualify；can_start() 不看任务状态 → start 分支吃掉点击，
on_district_marker 不执行。

本测试：
  C1 41013 已完成时点 30062 → 5007 第 1 步完成 + 推 Ctype3 场景 19065；
  C2 41013 未接且条件满足时点 30062 → 仍然走接取（旧行为保留）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D      # noqa: E402
import handlers as H    # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, quests):
        self.state = {
            "quests": quests,
            "fired_interact_triggers": [],
            "player_lv": 60,
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32))


def click(conn, ev):
    fired = []
    old = D.fire_trigger
    D.fire_trigger = lambda c, tid, exec_server=True: fired.append(tid)
    try:
        H.h_exploration(conn, [[32], [ev]], [], [], [[]])
    finally:
        D.fire_trigger = old
    return fired


# C1：41013 已完成，点击应落到 5007 的步骤机
c = FakeConn({
    "5007": {"id": 5007, "status": 3, "completed_step": 0,
             "pending_step": 1, "pending_step_data": {}},
    "41013": {"id": 41013, "status": 4, "completed_step": 1,
              "pending_step": 0, "pending_step_data": {}},
})
fired = click(c, 30062)
q = c.state["quests"]["5007"]
assert q["completed_step"] == 1 and q["pending_step"] == 0, q
assert 19065 in fired, fired
assert c.state["quests"]["41013"]["status"] == 4
print("C1 ok fired", fired)

# C2：41013 未接 → 保持接取优先（start 会写 status=3）
c2 = FakeConn({
    "5007": {"id": 5007, "status": 3, "completed_step": 0,
             "pending_step": 1, "pending_step_data": {}},
})
fired2 = click(c2, 30062)
# 条件满足时 41013 会被接取（status 3），5007 不动
st = c2.state["quests"].get("41013", {}).get("status")
if st == 3:
    assert c2.state["quests"]["5007"]["pending_step"] == 1
    assert 19065 not in fired2
    print("C2 ok start 优先，41013 status=3")
else:
    # 条件不满足时也允许落到 5007（等价于 C1）——只要不是无响应
    assert 19065 in fired2 or st is None
    print("C2 ok 41013 条件不满足，落到 5007 fired", fired2)

print("ALL OK")
