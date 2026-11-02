"""一次性功能测试（2026-10-13 晚）：world_event 故事点回退。

20513「クロスベル警察学校の依頼(1)」的交付点 20527（ホアン/警察学校[6004]）
只存在于 world_event 表——点击此前查不到表 → "没反应"（用户实机）。
修复后：32[20527] → on_district_marker 回退世界表 → 步骤机通用逻辑 →
complete_step(1) → advance 25413（atype3 → step2 == stepCount）→
complete_step(2)（待公会报告）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


Q.persist = lambda conn: None

# 表已抽取 + 规范化
row = D.world_event(20527)
assert row and int(row.get("_quest_id") or 0) == 20513 \
    and int(row.get("_step_npc_enabled") or 0) == 1 \
    and int(row.get("_step_npc_closed") or 0) == 2, \
    "world_event 20527 应规范化抽取，实际 %s" % (row,)
print("world_event table OK:", row)

c = FakeConn({"quests": {"20513": {"id": 20513, "status": 3,
                                  "completed_step": 0, "pending_step": 1,
                                  "pending_step_data": {}}}})
assert Q.on_district_marker(c, 20527) is True, \
    "点交付点 20527 应被认（此前 False='没反应'）"
q = c.state["quests"]["20513"]
assert int(q["completed_step"]) == 2 and int(q["pending_step"]) == 0, \
    "20513 应推到全部步骤完成（待公会报告），实际 %s" % q
print("20513 deliver OK:", q)

# 对照：普通 district_event 不受影响
assert D.district_event(125103) is not None
assert D.world_event(125103) is not None, "同号故事点也应在世界表（各自命名空间）"
print("district/world namespaces OK")

# 协议层：故事点点击走 cmd 128（WorldEventCheck）——晚九修
import handlers as H

c2 = FakeConn({"quests": {"20513": {"id": 20513, "status": 3,
                                    "completed_step": 0, "pending_step": 1,
                                    "pending_step_data": {}}}})
H.h_exploration(c2, [[128], [20527]], [], [], [])
assert c2.state["quests"]["20513"]["completed_step"] == 2, \
    "128[20527] 应走步骤机推进 20513，实际 %s" % c2.state["quests"]["20513"]
assert any(p[1] == [[7], [1]] for p in c2.pushes), \
    "128 处理成功应回 [7][1]（有事件），pushes=%s" % (c2.pushes,)
print("128 WorldEventCheck OK")

# 未知 id：仍回 [7][0]（无事件）
c3 = FakeConn({})
H.h_exploration(c3, [[128], [999999]], [], [], [])
assert c3.pushes and c3.pushes[-1][1] == [[7], [0]], "未知 id 应回 [7][0]"
print("128 unknown-id OK")

print("ALL OK")
