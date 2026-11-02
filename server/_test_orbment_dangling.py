# -*- coding: utf-8 -*-
"""③⁷⁹f orbmentM「错乱」数据侧自愈测试。

实机存档里发现的脏数据：role-local-62105 槽3 的账本 =
iid 300006 / 背包槽 28，但 items 里没有 300006 这条记录（已被卖掉/合成）。
客户端 Orbment.OnDeserialized 对每个 slot：
    GetQuartzByBackpackItemId(Quartz, iid) → null → InsertQuartz(slot, null)
→ HasQuartz(slot)=true 但 GetQuartz(slot)=null → 面板任何 GetQuartz().Id
都 NRE / 渲染错乱。

handlers._valid_quartz_slot + _orbment_payload 的规则：
  B1 记录不存在 → 该槽从同步载荷里丢弃（不发给客户端）
  B2 sid 与记录对不上 → 按 iid 重新定位并回写账本
  B3 M 石英记录不存在 → master_quartz_sid=0（M 槽按空处理）
  B4 M 石英存在 → 正常下发
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H


class FakeConn:
    def __init__(self, state):
        self.state = state

    def push(self, *a, **kw):
        pass


def _state(items, orbs):
    return {"roles_owned": [62105], "items": items,
            "orbments": {"role-local-62105": orbs}}


# ---- B1/B2/B3 --------------------------------------------------------------
c = FakeConn(_state(
    items={"304003": {"a": 1, "slot": 27, "bp": 8, "loc": 3}},
    orbs={"iids": {"3": 300006, "4": 304003},
          "slots": {"3": 28, "4": 99},
          "master_sid": 20, "master_iid": 91002}))
o = json.loads(H._orbment_payload(c))["orbments"]["role-local-62105"]
assert o["slot_quartz_iids"] == {"4": 304003}, o
assert o["slot_quartz_sids"] == {"4": 27}, o
assert o["master_quartz_sid"] == 0, o
assert c.state["orbments"]["role-local-62105"]["slots"]["4"] == 27, \
    c.state["orbments"]["role-local-62105"]
print("B1 OK：已不存在的 iid 槽被丢弃（62105 槽3 / 300006）")
print("B2 OK：sid 失效按 iid 重新定位并回写账本（99 -> 27）")
print("B3 OK：M 石英记录不存在 -> master_quartz_sid=0")

# ---- B4 --------------------------------------------------------------------
c2 = FakeConn(_state(
    items={"304003": {"a": 1, "slot": 27, "bp": 8, "loc": 3},
           "91002": {"a": 1, "slot": 20, "bp": 8, "loc": 3}},
    orbs={"iids": {"4": 304003}, "slots": {"4": 27},
          "master_sid": 20, "master_iid": 91002}))
o2 = json.loads(H._orbment_payload(c2))["orbments"]["role-local-62105"]
assert o2["master_quartz_sid"] == 20, o2
assert o2["slot_quartz_sids"] == {"4": 27}, o2
print("B4 OK：M 石英存在 -> sid 正常下发")

print()
print("ALL OK")
