# -*- coding: utf-8 -*-
"""战斗训练「挑战次数」每日复位（2026-11-02 用户第 3 条）。

D1 同一天（qb_entrance_day 已等于业务日）→ 不复位
D2 跨日 → 只清有次数限制（_dailyTimes != -1）的关卡，无限关保留
D3 旧档没有 qb_entrance_day → 首次调用复位一次并记基线
D4 S_TRAINING_EVENT Sync 走真实 handle：换日后回复的 entrance 已清空
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import energy as E
import quests as Q
import training as T
import rpc_ids as R

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def find_stage(limited=True):
    for te, row in T._load().items():
        dt = int(row.get("_dailyTimes") or -1)
        if (dt != -1) == limited:
            return str(te)
    raise AssertionError("training_event 表里找不到对应关卡")


LIMITED = find_stage(True)
UNLIMITED = find_stage(False)
print("limited stage", LIMITED, "dailyTimes",
      T.stage(LIMITED).get("_dailyTimes"))
print("unlimited stage", UNLIMITED, "dailyTimes",
      T.stage(UNLIMITED).get("_dailyTimes"))

_real_day = E.business_day
DAY = 20000
E.business_day = lambda now=None: DAY

# ---- D1：同一天不复位 -----------------------------------------------------
c1 = FakeConn({"qb_entrance": {LIMITED: 3, UNLIMITED: 4},
               "qb_entrance_day": DAY})
assert T._rollover_daily(c1) is False
assert c1.state["qb_entrance"] == {LIMITED: 3, UNLIMITED: 4}
assert c1.state["qb_entrance_day"] == DAY
print("D1 OK：同日不复位")

# ---- D2：跨日 → 只清有限次数的关卡 ---------------------------------------
c2 = FakeConn({"qb_entrance": {LIMITED: 3, UNLIMITED: 4},
               "qb_entrance_day": DAY - 1})
assert T._rollover_daily(c2) is True
assert LIMITED not in c2.state["qb_entrance"]
assert c2.state["qb_entrance"].get(UNLIMITED) == 4
assert c2.state["qb_entrance_day"] == DAY
print("D2 OK：跨日清零有限关，无限关保留")

# ---- D3：旧档没有日基线 → 首次复位一次 -----------------------------------
c3 = FakeConn({"qb_entrance": {LIMITED: 2}})
assert T._rollover_daily(c3) is True
assert c3.state["qb_entrance"] == {}
assert c3.state["qb_entrance_day"] == DAY
# 再调一次（同一天）不再复位
assert T._rollover_daily(c3) is False
print("D3 OK：旧档首次复位且幂等")

# ---- D4：handle(Sync) 走真实路径 -----------------------------------------
c4 = FakeConn({"qb_entrance": {LIMITED: 5}, "qb_entrance_day": DAY - 2})
T.handle(c4, [[1]], [[]], [], [])
payload = None
for mod, u32, u64, s32, strs in c4.pushes:
    if mod == R.C_TRAINING_EVENT and u32 and u32[0] == [17]:
        payload = strs[0][0]
assert payload is not None, c4.pushes
data = __import__("json").loads(payload)
assert data["entrance"].get(LIMITED, 0) == 0, data
print("D4 OK：Sync 回包 entrance 已清空 ->", data["entrance"])

E.business_day = _real_day
print("ALL OK")
