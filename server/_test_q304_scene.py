# -*- coding: utf-8 -*-
"""quest 304 步3完成场景重复补播 → 客户端 AVG 卡死（2026-10-18）。

实机：12:31:27 点光点 53404 完成步3 → 通用路径 fire 130428（AVG 10062）
并记入 fired；AVG 尾 130432 在 12:31:33 推进到步4 → set_step(4) 的
_fire_done_scene_without_plate 又 fire 了同一步的兄弟场景 130429
（AVG 20102），它的尾触发器也是 130432 → 客户端
`_triggerID == evt.EventID` 判重复，直接 return 不走 OnAvgFinish →
AVG 面板永久卡死（output_log 12:31:41）。

覆盖：
  Q304-1 没有已播记录 → 只 fire 一个候选（130428/130429 之一）并记账；
  Q304-2 同一步任一候选已播 → 不再 fire 另一个（本次修复的核心）；
  Q304-3 先播的是 130429 → 130428 也不再补播；
  Q304-4 其它步骤不受影响（304 步2 仍按候选补播）。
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


def fired_triggers(c):
    out = []
    for _m, u32, _s32, _st in c.pushes:
        # Q.push_trigger: uint32 = [[512], [ok, tid]]
        if u32 and u32[0] and u32[0][0] == 512 and len(u32) > 1 and u32[1]:
            out.append(u32[1][1])
    return out


def st(fired):
    return {"fired_interact_triggers": list(fired),
            "quests": {"304": {"id": 304, "status": 3,
                               "completed_step": 3, "pending_step": 4,
                               "pending_step_data": {}}}}


# Q304-1 无记录 → 只推一个候选
c = FakeConn(st([]))
Q._fire_done_scene_without_plate(c, 304, 3)
tr = fired_triggers(c)
assert len(tr) == 1 and tr[0] in (130428, 130429), tr
assert c.state["fired_interact_triggers"] == [tr[0]], c.state
print("Q304-1 无记录 -> 只补播 %s OK" % tr[0])

# Q304-2 130428 已播 → 不得补 130429（实机卡死场景）
c = FakeConn(st([130428]))
Q._fire_done_scene_without_plate(c, 304, 3)
assert fired_triggers(c) == [], ("已播过同一步场景，不得再补兄弟场景", c.pushes)
assert c.state["fired_interact_triggers"] == [130428], c.state
print("Q304-2 已播 130428 -> 不补 130429 OK")

# Q304-3 130429 已播 → 不得补 130428
c = FakeConn(st([130429]))
Q._fire_done_scene_without_plate(c, 304, 3)
assert fired_triggers(c) == [], c.pushes
print("Q304-3 已播 130429 -> 不补 130428 OK")

# Q304-4 其它步骤仍正常（步2 的候选 130426）
c = FakeConn({"fired_interact_triggers": [], "quests": {}})
Q._fire_done_scene_without_plate(c, 304, 2)
tr = fired_triggers(c)
assert tr == [130426], tr
print("Q304-4 步2 仍正常补播 130426 OK")

print("ALL OK")
