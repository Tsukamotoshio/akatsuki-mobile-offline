# -*- coding: utf-8 -*-
"""③⁶⁸ 毎日討伐（type16 每日任务）修复自测（2026-10-16）。

用户实报："每日讨伐B区划接取后点击下一步直接完成了"——旧行为把目的地光点
当普通步骤点 complete_step 一步推完。修复：点光点 = 打开对应探索地列表
（进本），完成改为"清掉对应难度区段"的摸球钩子（finish_daily_for_section）。

覆盖：
  D1 daily_sites.json 数据（20005→inst12/5031-5034；20001→inst25）；
  D2 点 de[20010]（20005 的目的地光点）不推步、改为推探索地列表触发器；
  D3 通关 5032（B区画中級-2）→ 20005 全步骤完成（status=3 待公会報告，
     不发奖励触发器）；
  D4 边界：别的 section 不推进；已完成/待報告的再清不重复；
  D5 公会報告（Q.complete = h_quest 258）→ status=4 完成 + 奖励。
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


def st(qid, pend, comp, status=3):
    return {"quests": {str(qid): {"id": qid, "status": status,
                                  "completed_step": comp,
                                  "pending_step": pend,
                                  "pending_step_data": {}}}}


# D1 数据
ds = Q._daily_sites_data()
rec = ds.get("20005") or {}
assert rec.get("instance") == 12, rec
assert sorted(rec.get("sections") or []) == [5031, 5032, 5033, 5034], rec
assert (ds.get("20001") or {}).get("instance") == 25, ds.get("20001")
print("D1 数据 OK：%d 个每日任务，20005=%s" % (len(ds), rec))

# D2 点目的地光点 → 不推步 + 打开探索地列表
c = FakeConn(st(20005, 1, 0))
assert Q.on_district_marker(c, 20010) is True
q = c.state["quests"]["20005"]
assert q["pending_step"] == 1 and q["status"] == 3, "不得推步/完成: %s" % q
tp = [p[1] for p in c.pushes if p[1] and p[1][0] == [512]]
assert tp, "应推探索地列表触发器: %s" % c.pushes
print("D2 点光点=进本入口 OK（推了 %s）" % tp)

# D2b 2026-10-18 13:00 实机（20008）：1 步任务的 pending_step=1 是正常
#     进行中，visible_quests 的"坏状态自愈"不得把它改成 completed=1。
c = FakeConn(st(20005, 1, 0))
Q.visible_quests(c)
q = c.state["quests"]["20005"]
assert q["pending_step"] == 1 and q["completed_step"] == 0, q
print("D2b 1 步任务进行中不被坏状态自愈 OK")

# D3 通关对应 section + 讨伐计数达标 → 只推步骤，任务本体留到公会報告
c = FakeConn(st(20005, 1, 0))
c.state["quests"]["20005"]["pending_step_data"] = {
    "killed_mobs": {"100185": 6}}       # 20005 = 100185×6
doneq = Q.finish_daily_for_section(c, 5032)
assert doneq == [20005], doneq
q = c.state["quests"]["20005"]
assert q["status"] == 3, q                      # 仍 Pending（显示「報告」）
assert q["pending_step"] == 0 and q["completed_step"] == 1, q
assert not (c.state.get("pending_exp") or {}).get(1), \
    "未報告前不应发 _triggerOnReward 经验: %s" % c.state.get("pending_exp")
print("D3 通关 5032 + 讨伐计数达标 -> 20005 全步骤完成（status=3 待報告）OK")

# D3b 2026-10-18 实机（太阳の岩 20008）：没打够 check 触发器要求的只数，
#     通关 section 也不能完成——旧实现在这里无条件 complete_step。
c = FakeConn(st(20005, 1, 0))
c.state["quests"]["20005"]["pending_step_data"] = {
    "killed_mobs": {"100185": 1}}
assert Q.finish_daily_for_section(c, 5032) == [], "计数未达标不得完成"
q = c.state["quests"]["20005"]
assert q["pending_step"] == 1 and q["completed_step"] == 0, q
print("D3b 计数未达标（1/6）通关 -> 不完成 OK")

# D4 边界
c = FakeConn(st(20005, 1, 0))
assert Q.finish_daily_for_section(c, 5038) == [], "上級段不应完成中級讨伐"
c2 = FakeConn(st(20005, 0, 1, status=4))
assert Q.finish_daily_for_section(c2, 5032) == [], "已完成不重复"
# 已在"待報告"窗口（completed=1/pending=0）再通关不重复推
c3 = FakeConn(st(20005, 0, 1, status=3))
assert Q.finish_daily_for_section(c3, 5032) == [], "待報告窗口不重复推"
print("D4 边界 OK")

# D5 玩家在公会報告（258 → Q.complete）才真正完成 + 发奖励
assert Q.complete(c, 20005) is True
q = c.state["quests"]["20005"]
assert q["status"] == 4 and q["completed_step"] == 1, q
print("D5 公会報告 -> 20005 完成 OK")

print("ALL OK")
