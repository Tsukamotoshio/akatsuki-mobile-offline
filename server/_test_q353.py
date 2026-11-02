# -*- coding: utf-8 -*-
"""③⁷⁹m quest 353 讨伐计数步自测（2026-10-18）。

用户实报："矿山的手配魔兽任务为什么没有完成"。
数据：353 マインツ鉱山の手配魔獣，步1 = 击破 100227（グランドファング）
×1（check 触发器 135306，_cQuestMob1Id=100227），步2 = 報告。
旧实现：点光点 135302 直接 complete_step(1) → 跳过讨伐；且从不记击破。

修复：
  * on_district_marker 遇到"讨伐计数步"不推进（等击破）；
  * battle 胜利 → quests.on_enemy_killed 记账 killed_mobs + 推 529；
    满足后 2s 补推 check 触发器（135306 → AVG 29046 + 步2）。

覆盖：
  T1 _mob_check_conditions(135306) = [(100227,1)]；
  T2 点 135302（pending1）→ 不推进；
  T3 击破 100227 → 529 killed_mobs + 2s 后推 135306 → 步2；
  T4 击破别的怪 → 不计数；
  T5 步2（報告）不再计 100227。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def qstate(pending, completed, status=3):
    return {"quests": {"353": {"id": 353, "status": status,
                               "pending_step": pending,
                               "completed_step": completed,
                               "pending_step_data": {}}},
            "scene_last_ts": 0}


def triggers(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [512]:
            out.append(u32[1])
    return out


def q529(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [529]:
            out.append((u32[1], strs))
    return out


# T1 条件解析
assert Q._mob_check_conditions(135306) == [(100227, 1)], \
    Q._mob_check_conditions(135306)
print("T1 135306 条件 = 100227 ×1 OK")

# T2 点光点不推进
c = FakeConn(qstate(1, 0))
assert Q.on_district_marker(c, 135302) is True
q = c.state["quests"]["353"]
assert q["pending_step"] == 1 and q["completed_step"] == 0, q
print("T2 讨伐步点光点不推进 OK")

# T3 击破 100227 → 529 + 2s 后 135306 → 步2（最后一步 → 待公会报告）
c = FakeConn(qstate(1, 0))
assert Q.on_enemy_killed(c, [100227, 100221]) is True
q = c.state["quests"]["353"]
assert q["pending_step_data"].get("killed_mobs", {}).get("100227") == 1, q
assert q529(c), c.pushes
time.sleep(2.6)
assert [1, 135306] in triggers(c), c.pushes
q = c.state["quests"]["353"]
# 353 = 2 步（步2 報告）：135306 的 atype3 step2 >= stepCount →
# complete_step(2) = 全部步骤完成（待公会报告），由玩家 258 报告收尾。
assert q["completed_step"] == 2 and q["pending_step"] == 0, q
assert q["status"] == 3, q
assert q.get("check_fired") == 1, q
print("T3 击破 100227 → 529 + check 135306 → 待公会报告 OK")

# T4 击破别的怪不计数
c = FakeConn(qstate(1, 0))
assert Q.on_enemy_killed(c, [100221]) is False
q = c.state["quests"]["353"]
assert q["pending_step"] == 1
assert not q529(c)
print("T4 无关怪不计数 OK")

# T5 步2（報告）不再计 100227
c = FakeConn(qstate(2, 1))
assert Q.on_enemy_killed(c, [100227]) is False
print("T5 步2（報告）不再计 100227 OK")

# T6 advance_after 到最后一步 → 全部步骤完成（不留 pending==stepCount）
c = FakeConn(qstate(1, 0))
Q.advance_after(c, 353, 1)
q = c.state["quests"]["353"]
assert q["completed_step"] == 2 and q["pending_step"] == 0, q
print("T6 推进到最后一步 → 待公会报告 OK")

# T7 visible_quests 坏状态自愈（pending==stepCount → completed=stepCount）
c = FakeConn(qstate(2, 1))
Q.visible_quests(c)
q = c.state["quests"]["353"]
assert q["completed_step"] == 2 and q["pending_step"] == 0, q
print("T7 坏状态自愈（KeyNotFound 根因）OK")

print("ALL OK")
