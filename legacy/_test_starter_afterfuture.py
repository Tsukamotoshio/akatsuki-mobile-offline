# -*- coding: utf-8 -*-
"""2026-10-30 线上三连修复。

  C1 新档模板 BC(1)/友情(48) 初值为 0
  C2 已发 100 万 BC / 1000 友情的一次性回收（不足按 0）
  C3 回收幂等（标记 starter_grant_reclaimed_v1）
  C4 教学 quest 9004 已完成、但无 gacha_draws → box 1 仍可抽
  C5 After/Future 日期覆盖只在主线最终话 932 完成后推送
  C6 SAVE_KEYS 包含回收标记
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import currency as CUR       # noqa: E402
import handlers as H         # noqa: E402
import quests as Q           # noqa: E402
import rpc_ids as R          # noqa: E402


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---- C1 模板初值 ---------------------------------------------------------
tpl = json.load(open(os.path.join(HERE, "save_state.fresh_newgame_template.json"),
                     encoding="utf-8"))
assert tpl["currencies"]["1"] == 0, tpl["currencies"]["1"]
assert tpl["currencies"]["48"] == 0, tpl["currencies"]["48"]
print("C1 OK：新档模板 BC/友情初值 0")

# ---- C2 回收 -------------------------------------------------------------
c = FakeConn({"currencies": {"1": [856515, 0], "48": [1000, 0]}})
n = CUR.reclaim_starter_grant(c)
assert n == 2, n
assert c.state["currencies"]["1"] == [0, 0]
assert c.state["currencies"]["48"] == [0, 0]
assert c.state["starter_grant_reclaimed_v1"] is True
print("C2 OK：1M/1000 回收，余额压到 0")

c2 = FakeConn({"currencies": {"1": [998500, 0], "48": 1000}})
assert CUR.reclaim_starter_grant(c2) == 2
assert c2.state["currencies"]["1"] == [0, 0]
assert c2.state["currencies"]["48"] == [0, 0]
print("C2b OK：不足/列表与整数两种写法都能回收")

# ---- C3 幂等 -------------------------------------------------------------
c3 = FakeConn({"currencies": {"1": [0, 0], "48": [0, 0]}})
assert CUR.reclaim_starter_grant(c3) == 0
assert c3.state["starter_grant_reclaimed_v1"] is True
# 标记已存在时即使余额又变多也不再扣
c3.state["currencies"]["1"] = [999999, 0]
assert CUR.reclaim_starter_grant(c3) == 0
assert c3.state["currencies"]["1"] == [999999, 0]
print("C3 OK：回收只执行一次")

# ---- C4 教学抽卡 ---------------------------------------------------------
g = FakeConn({"quests": {"9004": {"status": 4}}})
ids = H._valid_gacha_box_ids(g)
assert 1 in ids, ("quest9004 完成但没抽过时 box 1 应可抽", ids)
g2 = FakeConn({"quests": {"9004": {"status": 4}}, "gacha_draws": {"1": 1}})
ids2 = H._valid_gacha_box_ids(g2)
assert 1 not in ids2, ("已抽 1 次后 box 1 应消失", ids2)
print("C4 OK：教学卡池单抽不再被误判为已抽")

# ---- C5 After/Future 门槛 -----------------------------------------------
base = {"quests": {}}
c5 = FakeConn(copy.deepcopy(base))
Q.push_after_future_dates(c5)
assert not c5.pushes, c5.pushes
c5.state["quests"]["932"] = {"status": 3}
Q.push_after_future_dates(c5)
assert not c5.pushes, c5.pushes
c5.state["quests"]["932"] = {"status": 4}
Q.push_after_future_dates(c5)
assert len(c5.pushes) == len(Q.AFTER_FUTURE_QUESTS), len(c5.pushes)
assert all(p[0] == R.C_QUEST for p in c5.pushes)
print("C5 OK：主线 932 完成前不推 After/Future 日期")

# ---- C6 存档白名单 -------------------------------------------------------
assert "starter_grant_reclaimed_v1" in Q.SAVE_KEYS
print("C6 OK：回收标记已进 SAVE_KEYS")

print("ALL OK")
