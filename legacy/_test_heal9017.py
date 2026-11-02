# -*- coding: utf-8 -*-
"""③⁶⁹ 装備按钮解锁（抽卡教学 9017）自愈测试（2026-10-16 / wa258 改）。

装備按钮门控 = quest 9017 完成（资源实读：TriggerTogglable 条件 90180）。
9017 是「支援要請（抽卡）首次教学」；旧实现推 95171 把它打开后，客户端
town 的引导会挡住输入（2026-10-26 实机）。现改为直接补记完成并推 514。

覆盖：
  H1 101 完成 → 9017 直接 status 4（completed_step 2）+ 推 514；
  H2 幂等：已完成后再调不再推；
  H3 新手未过（101 未完成）不补；
  H4 考试期引导 9002/9003 进行中也同样补记完成（不再下发 9017 引导）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# H1 自愈补记完成
c = FakeConn({"quests": {"101": {"id": 101, "status": 4, "completed_step": 1,
                                 "pending_step": 0, "pending_step_data": {}}}})
assert Q._heal_9017(c) is True
q = c.state["quests"]["9017"]
assert q["status"] == 4 and q["completed_step"] == 2, q
tp = [p[1] for p in c.pushes if p[1]]
assert [[514], [9017]] in tp, tp
print("H1 9017 直接补记完成（514）OK")

# H2 幂等
assert Q._heal_9017(c) is False
print("H2 幂等 OK")

# H3 新手未过不补
c2 = FakeConn({})
assert Q._heal_9017(c2) is False
print("H3 新手门 OK")

# H4 考试期引导（9002/9003）进行中也同样补记完成——9017 不再下发引导，
#    所以不会再和 9002/9003 叠框。
c3 = FakeConn({"quests": {
    "101": {"id": 101, "status": 4, "completed_step": 1,
            "pending_step": 0, "pending_step_data": {}},
    "9002": {"id": 9002, "status": 3, "completed_step": 0,
             "pending_step": 1, "pending_step_data": {}},
}})
assert Q._heal_9017(c3) is True
assert c3.state["quests"]["9017"]["status"] == 4
print("H4 考试期引导中亦补记完成 OK（无 9017 引导可叠）")

print("ALL OK")
