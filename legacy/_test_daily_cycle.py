# -*- coding: utf-8 -*-
"""③⁷⁹f 毎日討伐（type16）周期复位自测。

用户实报："リッター街道的毎日討伐还没接就消失了，通关完利塔就没了。"
实证：quest 20001-20019 = type16 Daily，_expirable=1 / _dateCycle=1440 分钟 /
_dateTimeZone=9 / _dateStart=201608010600 → JST 06:00 换日。客户端把服务器
任务表里的条目不删就永远显示 Completed；原版由服务器每期复位（客户端
PlayerQuest.HandleResetCmd=517 删条目 → QuestUtil.GetStatus 回到设计表
_triggerOnQualify 现算 = 重新可接）。本服此前没有复位。

覆盖：
  DC1 周期表只含 type16 且 _dateCycle>0 的任务
  DC2 首次看到只记基线，不复位（防上线瞬间清档）
  DC3 跨期：进行中(3)/已完成(4)条目删除 + 推 517
  DC4 同期重复调用不再推包
  DC5 未接取的任务不推包
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _pushes_reset(conn):
    return [p for p in conn.pushes
            if p[1] and p[1][0] and p[1][0][0] == 517]


# ---- DC1 周期表 -------------------------------------------------------------
rows = Q._daily_cycle_rows()
ids = [r[0] for r in rows]
assert 20001 in ids and 20019 in ids, ids
assert 10506 not in ids and 10501 not in ids, ids
for qid, cyc_sec, start in rows:
    assert cyc_sec == 1440 * 60, (qid, cyc_sec)
print("DC1 OK：%d 个日替任务（20001-20019，周期 1440 分）" % len(ids))

# ---- DC2 首次只记基线 -------------------------------------------------------
c = FakeConn({"quests": {"20006": {"id": 20006, "status": 3}}})
n = Q.daily_quests_rollover(c)
assert n == 0 and not _pushes_reset(c), (n, c.pushes)
assert "20006" in c.state["daily_cycle"], c.state.get("daily_cycle")
assert c.state["quests"]["20006"]["status"] == 3
print("DC2 OK：首次记账不复位")

# ---- DC3 跨期复位（进行中 + 已完成） ---------------------------------------
cur = c.state["daily_cycle"]["20006"]
c.state["daily_cycle"]["20006"] = cur - 1
c.state["quests"]["20006"] = {"id": 20006, "status": 3}
c.pushes = []
n = Q.daily_quests_rollover(c)
assert n == 1, n
assert "20006" not in c.state["quests"], c.state["quests"]
p = _pushes_reset(c)
assert len(p) == 1 and p[0][1][1] == [20006], p
assert c.state["daily_cycle"]["20006"] == cur
print("DC3a OK：跨期删除进行中任务 + 推 517")

c.state["daily_cycle"]["20006"] = cur - 1
c.state["quests"]["20006"] = {"id": 20006, "status": 4}
c.pushes = []
n = Q.daily_quests_rollover(c)
assert n == 1 and "20006" not in c.state["quests"], (n, c.state["quests"])
print("DC3b OK：跨期删除已完成任务")

# ---- DC4 同期不重复 ---------------------------------------------------------
c.pushes = []
n = Q.daily_quests_rollover(c)
assert n == 0 and not _pushes_reset(c), (n, c.pushes)
print("DC4 OK：同期重复调用无动作")

# ---- DC5 未接取的不推包 -----------------------------------------------------
c.state["daily_cycle"]["20005"] = c.state["daily_cycle"].get("20005", cur) - 1
c.pushes = []
n = Q.daily_quests_rollover(c)
assert n == 0 and not _pushes_reset(c), (n, c.pushes)
assert c.state["daily_cycle"]["20005"] == cur
print("DC5 OK：未接取任务跨期只更新序号")

print()
print("ALL OK")
