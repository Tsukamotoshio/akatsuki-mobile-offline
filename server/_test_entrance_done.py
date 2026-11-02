# -*- coding: utf-8 -*-
"""关底球动画结束信号（S_DUNGEON cmd23）→ 立即执行 pending 的 259 结算。

2026-10-20 用户："探索地结算应该在关底球动画结束后立即弹出；加速状态下
固定 2 秒延迟太久。" 客户端最终层 CheckGoToNextFloor 发 23；服务器只执行
一次 pending 回调，之后重复信号忽略。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as D      # noqa: E402


class FakeConn:
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = FakeConn()
D._on_entrance_done(c)                    # 没有 pending：静默忽略
assert "_pending_clear_reward" not in c.state

called = []
c.state["_pending_clear_reward"] = lambda: called.append(1)
D.handler(c, [[D.S_ENTRANCE_DONE], []], [[]])
assert called == [1], called
assert "_pending_clear_reward" not in c.state
print("E1 OK：cmd23 -> pending 结算立即执行一次")

D._on_entrance_done(c)                    # 重复信号
assert called == [1], called
print("E2 OK：重复 cmd23 不会二次结算")

# 非 23 的其它 cmd 不应触发 pending
c2 = FakeConn()
called2 = []
c2.state["_pending_clear_reward"] = lambda: called2.append(1)
D.handler(c2, [[D.S_TICK], []], [[]])
assert called2 == [] and "_pending_clear_reward" in c2.state
print("E3 OK：其它 cmd 不影响 pending")

print("ALL OK")
