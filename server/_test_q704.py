# -*- coding: utf-8 -*-
"""③⁸⁵ quest 704「晩餐会の出来事」剧情/战斗顺序自测（2026-10-20）。

用户实报："晚餐会应该先战斗后跳剧情，实机那一步先把战斗后的剧情跳出来了
再进入的战斗"。

数据链（trigger 表 + AVG 台词实读）：
  步3 进行中 170431 / AVG 10617（晩餐会对话 → アイリ登场 →「来るぞ！」）
      → 尾 60702（mob 1548 战斗1）
  步3 完成场景 170432 / AVG 10618（战后对话：ナハト力尽 → ジン登场 →
      魔獣出现）→ 尾 60703（mob 1549 战斗2）
  步4 进行中 170439 / AVG 10618（与步3完成场景同段，必须跳过）
  步4 完成场景 170434 / AVG 10619（ジン/战后总结）→ 尾 170435 → 步5

修复：
  * 704 加入 PENDING_SCENE_QUESTS：进入步3 自动播 170431（战斗1 之前）；
  * STORY_BATTLE_CHECK 加 60702→704：战斗1 胜利后补 170408（AVG 10618）；
  * _fire_pending_scene：进行中场景与上一步完成场景同 AVG → 跳过
    （步4 的 170439 不再重播 10618 / 重开战斗2）；
  * 60703（战斗2）不进表：between 态由 _advance_between_after_battle 推进。

覆盖：
  P1 步3 进行中场景 = 170431；
  P2 set_step(3) 推 [1,170431]（先剧情，后战斗1）；
  P3 60702 映射 704、60703 不映射；
  P4 after_story_battle(60702) → 先 complete_step(3) 再推 170408（AVG 10618）；
  P5 after_story_battle(60703) → 自动进步4，且不推 170439（同 AVG 去重）；
  P6 无关战斗 60704 不推进。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q

Q.persist = lambda conn: None
Q._log = lambda msg: None


class FakeConn:
    def __init__(self, pending, completed, fired=None):
        self.state = {
            "quests": {"704": {"id": 704, "status": 3,
                               "completed_step": completed,
                               "pending_step": pending,
                               "pending_step_data": {}}},
            "q704": {"step": pending},
            "fired_interact_triggers": list(fired or []),
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def triggers(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [512]:
            out.append(u32[1])
    return out


# 数据前提
assert D.scene_trigger_for_step(704, 3) == 170432
assert (D.trigger(170431) or {}).get("_aAvgId") == 10617
assert (D.trigger(170432) or {}).get("_aAvgId") == 10618
assert (Q._avg_graph().get(10617) or {}).get("tail") == 60702
assert (Q._avg_graph().get(10618) or {}).get("tail") == 60703

# P1/P2 进入步3 → 先播 10617（战斗1 前）
assert Q.pending_scene_trigger(704, 3) == 170431
c = FakeConn(pending=2, completed=2)
Q.set_step(c, 704, 3)
assert [1, 170431] in triggers(c), c.pushes
print("P1/P2 OK：步3 开始推 170431（AVG 10617，战斗1 前剧情）")

# P3 战斗映射
assert Q.STORY_BATTLE_CHECK.get(60702) == 704
assert 60703 not in Q.STORY_BATTLE_CHECK
print("P3 OK：60702→704；60703 走 between 自动推进")

# P4 战斗1 胜利 → complete_step(3) + 170408（AVG 10618 战后对话）
c = FakeConn(pending=3, completed=2, fired=[170426, 170428, 170431])
Q.after_story_battle(c, 60702)
q = c.state["quests"]["704"]
assert q["completed_step"] == 3 and q["pending_step"] == 0, q
assert [1, 170408] in triggers(c), c.pushes
print("P4 OK：战斗1 后推 170408（AVG 10618），完成窗口已建")

# P5 战斗2 胜利 → 自动进步4 → 播下一步 check 场景 170409（AVG 10619）；
#    170439 与 170432 同 AVG → 不重播
c = FakeConn(pending=0, completed=3, fired=[170426, 170428, 170431, 170432])
Q.after_story_battle(c, 60703)
q = c.state["quests"]["704"]
assert q["completed_step"] == 4 and q["pending_step"] == 0, q
assert [1, 170409] in triggers(c), c.pushes
assert [1, 170439] not in triggers(c), c.pushes
print("P5 OK：战斗2 后自动播 170409（AVG 10619 战后剧情），未重播 10618")

# P6 无关战斗不推进
c = FakeConn(pending=0, completed=3, fired=[170432])
Q.after_story_battle(c, 60704)
q = c.state["quests"]["704"]
assert q["pending_step"] == 0 and q["completed_step"] == 3, q
print("P6 OK：无关战斗 60704 不推进")

# P7 步4 点光点 170405：进行中场景与上一步同 AVG → 走通用完成路径，
#    播完成场景 170434（AVG 10619）。旧版会把点击吞掉（"卡住"）。
c = FakeConn(pending=4, completed=3, fired=[170426, 170428, 170431, 170432])
assert Q.on_district_marker(c, 170405) is True
q = c.state["quests"]["704"]
assert q["completed_step"] == 4 and q["pending_step"] == 0, q
assert [1, 170434] in triggers(c), c.pushes
assert [1, 170439] not in triggers(c), c.pushes
print("P7 OK：步4 点光点 → 完成步4 + 播 170434（AVG 10619），不再空点")

print("ALL OK")
