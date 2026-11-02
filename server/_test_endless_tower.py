# -*- coding: utf-8 -*-
"""无限之塔（2026-10-21）自测。

T1 endless_tower.json：200 层、第 1/200 层字段
T2 Sync(2) -> 4098 [0, >=1]（BuyApTimes 不能为 0，否则客户端死循环）
T3 StartStage(1) 钥匙够 -> 4097 [0,0,0] + 扣 1 钥匙 + 开战参数
T4 钥匙不足 -> 4097 [3, towerId]
T5 胜利收尾 after_battle(200001) -> quest 60501 Completed + 授星
T6 trigger 范围判定
T7 扫荡 -> 4097 [15]（客户端 OnFail 关 loading）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D              # noqa: E402
import energy as E              # noqa: E402
import items as IT              # noqa: E402
import quests as Q              # noqa: E402
import rewards as RW            # noqa: E402
import rpc_ids as R             # noqa: E402
import endless_tower as ET      # noqa: E402
import battle as B              # noqa: E402

# 测试隔离：不写存档、不真的开战/推送
Q.persist = lambda conn: None
IT._persist = lambda conn: None
RW._persist = lambda conn: None
STARTED = []
B.start_trigger_battle = lambda conn, mg, scene, trigger_id=0, count=None: \
    STARTED.append((mg, scene, trigger_id, count))


class FakeConn:
    def __init__(self):
        self.state = {"items": {}, "item_slot_next": 1, "currencies": {},
                      "energies": {"4096": 10}}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def last(c, module):
    ps = [p for p in c.pushes if p[0] == module]
    assert ps, "没有 %s 推送" % module
    return ps[-1]


def call(c, cmd, args):
    ET.handle(c, None, None, [[cmd], list(args)], [[]])


# ---- T1 表 ----------------------------------------------------------------
floors = ET._floors()
assert len(floors) == 200, len(floors)
f1 = ET.floor_row(1)
assert f1["quest"] == 60501 and f1["trigger"] == 200001, f1
assert f1["mob_group"] == 23571 and f1["scene"] == 208, f1
assert f1["cost"] == 1 and f1["stage_achvs"] == [362701, 362801, 362901], f1
assert ET.floor_row(200)["quest"] == 60700
print("T1 OK：endless_tower.json 200 层，第1层 quest60501/trigger200001/mob23571")

# ---- T2 Sync ---------------------------------------------------------------
c = FakeConn()
call(c, 2, [])
p = last(c, R.C_ENDLESS_TOWER)
assert p[3][0] == [4098], p
assert p[3][1][0] == 0 and p[3][1][1] >= 1, p
print("T2 OK：Sync -> 4098 %s（BuyApTimes>=1）" % (p[3],))

# ---- T3 StartStage ---------------------------------------------------------
c = FakeConn()
call(c, 1, [1, 0])
p = last(c, R.C_ENDLESS_TOWER)
assert p[3][0] == [4097] and p[3][1] == [0, 0, 0], p
assert E.get(c, 4096) == 9, E.get(c, 4096)
assert STARTED and STARTED[-1][0] == 23571 and STARTED[-1][1] == 208, STARTED
assert STARTED[-1][2] == 200001, STARTED
print("T3 OK：StartStage -> 4097 [0,0,0]，钥匙 10->9，开战 mob23571/scene208")

# ---- T4 钥匙不足 -----------------------------------------------------------
c = FakeConn()
c.state["energies"]["4096"] = 0
call(c, 1, [1, 0])
p = last(c, R.C_ENDLESS_TOWER)
assert p[3][0] == [4097] and p[3][1] == [3, 1], p
print("T4 OK：钥匙 0 -> 4097 [3,1]（客户端弹「鍵が足りません」）")

# ---- T5 胜利收尾 -----------------------------------------------------------
c = FakeConn()
ET.after_battle(c, 200001)
assert Q.done(c, 60501), Q.status(c, 60501)
print("T5 OK：after_battle(200001) -> quest 60501 Completed")

# ---- T6 trigger 范围 ------------------------------------------------------
assert ET.is_tower_trigger(200001) and ET.is_tower_trigger(200200)
assert not ET.is_tower_trigger(200000) and not ET.is_tower_trigger(200201)
print("T6 OK：tower trigger 200001-200200")

# ---- T7 扫荡 --------------------------------------------------------------
c = FakeConn()
call(c, 1, [1, 1])
p = last(c, R.C_ENDLESS_TOWER)
assert p[3][0] == [4097] and p[3][1] == [15], p
print("T7 OK：扫荡 -> 4097 [15]（OnFail 关 loading）")

print("ALL OK")
