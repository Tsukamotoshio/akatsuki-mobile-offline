# -*- coding: utf-8 -*-
"""全主线自查：MISSING_DIRECT 步骤的自动入场触发器（2026-10-18）。

audit_main_quests.py 找到 18 个"第 n 步完成没有 Ctype3+AVG 直接场景、
但 AVG 链里有尾触发器=推进触发器"的步骤。301/302/304 已有显式映射；
其余 9 个由 quests._auto_marker_scene 自动选：
  305 步1-5（530?）、307 步3、402 步6、403 步1、805 步3。
覆盖：
  A1 每个步骤点光点 → 推到 expected 入场触发器，并停在 completed=n 窗口；
  A2 305 步3 的 53504 是 world_event（不是 district_event）也能解析；
  A3 quest 304 的 Tio 分支 130430 补推进步4（原数据缺失）；
  A4 130432 / 130430 记录 q304_companion。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D      # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, qid, step):
        self.state = {
            "quests": {str(qid): {"id": qid, "status": 3,
                                  "completed_step": step - 1,
                                  "pending_step": step,
                                  "pending_step_data": {}}},
            "fired_interact_triggers": [],
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


CASES = [
    # (qid, step, marker event, expected entry trigger)
    (305, 1, 53502, 130529),
    (305, 2, 53503, 130535),
    (305, 3, 53504, 130541),      # world_event
    (305, 4, 53505, 130549),
    (305, 5, 53506, 130557),
    (307, 3, 53704, 130730),
    (402, 6, 54207, 140238),
    (403, 1, 54302, 140328),
    (805, 3, 180504, 180530),
]

for qid, step, evid, want in CASES:
    c = FakeConn(qid, step)
    fired = []
    old = D.fire_trigger
    D.fire_trigger = lambda conn, tid, exec_server=True: fired.append(tid)
    try:
        ok = Q.on_district_marker(c, evid)
    finally:
        D.fire_trigger = old
    assert ok, ("marker rejected", qid, step, evid)
    assert fired == [want], ("wrong auto scene", qid, step, fired, want)
    q = c.state["quests"][str(qid)]
    assert q["completed_step"] == step and q["pending_step"] == 0, (qid, step, q)
    print("A1 Q%s step %s event %s -> %s OK" % (qid, step, evid, want))

# A3：Tio 分支 130430 原数据只接 25227，服务器补 304 步3→4
c = FakeConn(304, 3)
D.exec_trigger(c, 130430)
assert c.state.get("q304_companion") == "tio", c.state.get("q304_companion")
q = c.state["quests"]["304"]
assert q["pending_step"] == 4 and q["completed_step"] == 3, q
print("A3 130430 ティオ分岐 -> 304 步4 + companion=tio OK")

# A4：Tita 分支记录
c = FakeConn(304, 3)
D.exec_trigger(c, 130432)
assert c.state.get("q304_companion") == "tita", c.state.get("q304_companion")
q = c.state["quests"]["304"]
assert q["pending_step"] == 4, q
print("A4 130432 ティータ分岐 -> 304 步4 + companion=tita OK")

print("ALL OK")
