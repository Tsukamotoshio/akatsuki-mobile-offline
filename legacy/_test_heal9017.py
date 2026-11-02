# -*- coding: utf-8 -*-
"""③⁶⁹ 装備按钮解锁（抽卡教学 9017）自愈测试（2026-10-16）。

装備按钮门控 = quest 9017 完成（资源实读：TriggerTogglable 条件 90180）。
9017 的接取触发器 95171 全库无客户端发送者（原版服务器下发），mock 漏做 →
按钮永远隐藏。_heal_9017：101 完成且 9017 未接/未完 → 推 95171 接取。

覆盖：
  H1 101 完成 → 自愈接取 9017（status 3）+ 推 [1,95171] + 513 Start；
  H2 幂等：已接后再调不再推；
  H3 新手未过（101 未完成）不接。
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


# H1 自愈接取
c = FakeConn({"quests": {"101": {"id": 101, "status": 4, "completed_step": 1,
                                 "pending_step": 0, "pending_step_data": {}}}})
assert Q._heal_9017(c) is True
q = c.state["quests"]["9017"]
assert q["status"] == 3, q
tp = [p[1] for p in c.pushes if p[1]]
assert [[512], [1, 95171]] in tp, tp
print("H1 自愈接取 9017 OK")

# H2 幂等
assert Q._heal_9017(c) is False
print("H2 幂等 OK")

# H3 新手未过不接
c2 = FakeConn({})
assert Q._heal_9017(c2) is False
print("H3 新手门 OK")

# H4 issue #14 叠框门：考试期引导（9002/9003）进行中 → 暂缓接 9017；
#    收尾（done）后照常接。
c3 = FakeConn({"quests": {
    "101": {"id": 101, "status": 4, "completed_step": 1,
            "pending_step": 0, "pending_step_data": {}},
    "9002": {"id": 9002, "status": 3, "completed_step": 0,
             "pending_step": 1, "pending_step_data": {}},
}})
assert Q._heal_9017(c3) is False, "考试期引导进行中不应下发 9017（#14 叠框）"
assert "9017" not in c3.state["quests"]
c3.state["quests"]["9002"]["status"] = 4          # 考试期引导收尾
c3.state["quests"]["9002"]["pending_step"] = 0
c3.state["quests"]["9002"]["completed_step"] = 1
assert Q._heal_9017(c3) is True, "考试期引导收尾后应恢复下发"
assert c3.state["quests"]["9017"]["status"] == 3
print("H4 issue #14 叠框门 OK（考试期引导中暂缓/收尾后恢复）")

print("ALL OK")
