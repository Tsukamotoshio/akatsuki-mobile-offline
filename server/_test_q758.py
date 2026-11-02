# -*- coding: utf-8 -*-
"""③⁸⁵ quest 758「公都警察の合同訓練」战斗后剧情自测（2026-10-20）。

用户实报："公都警察合同训练也是战斗后的剧情没播，点了没反应"。

数据链：
  步2 进行中 175829 / AVG 12631（合同訓練前对话）
  步2 完成场景 175830 / AVG 12632 尾 60756（mob 1713 模擬戦闘）
  步3 进行中 175835 / AVG 12632（与步2完成场景同段，必须跳过）
  步3 check 175808 / AVG 12634 = 战斗后的剧情 → 尾 175833 → 全部完成

修复：
  * 758 加入 PENDING_SCENE_QUESTS（步2 先播 12631）；
  * _play_next_check_scene：战斗/推进后若下一步的 check 是纯 AVG，
    直接完成下一步并播它（60756 胜利 → 12634）；
  * 175835 与 175830 同 AVG → 跳过，不重开战斗。

覆盖：
  S1 步2 开始推 175829（AVG 12631）；
  S2 60756 不进 STORY_BATTLE_CHECK（避免重播 12632/重开战）；
  S3 after_story_battle(60756) → 进步3 + 完成步3 + 推 175808（AVG 12634）；
  S4 不推 175835（同 AVG 去重）；
  S5 between 点击 175803 → 同样进步3 + 播 175808；
  S6 模拟战1（60755）战后 → 完成步2 + 推 check 175807（AVG 12632）；
  S7 进行中场景已播过后点 175803（用户卡住的档）→ 不重播 12631，
     直接完成步2 + 播完成场景 175830（AVG 12632）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q

Q.persist = lambda conn: None
Q._log = lambda msg: None


class FakeConn:
    def __init__(self, pending, completed, fired=None, ps_fired=None,
                 ps_at=0):
        self.state = {
            "quests": {"758": {"id": 758, "status": 3,
                               "completed_step": completed,
                               "pending_step": pending,
                               "pending_step_data": {}}},
            "q758": {"step": pending},
            "fired_interact_triggers": list(fired or []),
        }
        if ps_fired is not None:
            q = self.state["quests"]["758"]
            q["pending_scene_fired"] = ps_fired
            q["pending_scene_at"] = ps_at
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
assert D.scene_trigger_for_step(758, 2) == 175830
assert (D.trigger(175830) or {}).get("_aAvgId") == 12632
assert (Q._avg_graph().get(12632) or {}).get("tail") == 60756
assert (D.trigger(175808) or {}).get("_aAvgId") == 12634
# 用户："战后剧情动画要立刻衔接上" → 两场模拟战收尾延迟 1.5s
import battle as B
assert B._post_battle_delay(60755) == 1.5
assert B._post_battle_delay(60756) == 1.5

# S1 步2 开始 → 先播 12631
assert Q.pending_scene_trigger(758, 2) == 175829
c = FakeConn(pending=1, completed=1)
Q.set_step(c, 758, 2)
assert [1, 175829] in triggers(c), c.pushes
print("S1 OK：步2 开始推 175829（AVG 12631）")

# S2 60756 不映射（避免重播 12632 再开战）
assert 60756 not in Q.STORY_BATTLE_CHECK
print("S2 OK：60756 走 between 自动推进，不进 STORY_BATTLE_CHECK")

# S3/S4 战斗胜利 → 进步3 + 完成步3 + 播 12634；不重播 12632
c = FakeConn(pending=0, completed=2, fired=[175826, 175829, 175830])
Q.after_story_battle(c, 60756)
q = c.state["quests"]["758"]
assert q["completed_step"] == 3 and q["pending_step"] == 0, q
assert [1, 175808] in triggers(c), c.pushes
assert [1, 175835] not in triggers(c), c.pushes
print("S3/S4 OK：60756 战后 → 播 175808（AVG 12634），不重播 12632")

# S5 between 点击 175803 → 同样进步3 并播 12634
c = FakeConn(pending=0, completed=2, fired=[175826, 175829, 175830])
assert Q.on_district_marker(c, 175803) is True
q = c.state["quests"]["758"]
assert q["completed_step"] == 3 and q["pending_step"] == 0, q
assert [1, 175808] in triggers(c), c.pushes
print("S5 OK：between 点击 175803 → 进步3 + 播 175808")

# S6 模拟战1（60755）胜利 → 完成步2 + 播 check 175807（AVG 12632）
assert Q.STORY_BATTLE_CHECK.get(60755) == 758
c = FakeConn(pending=2, completed=1, fired=[175826, 175829],
             ps_fired=2)
Q.after_story_battle(c, 60755)
q = c.state["quests"]["758"]
assert q["completed_step"] == 2 and q["pending_step"] == 0, q
assert [1, 175807] in triggers(c), c.pushes
print("S6 OK：60755 战后 → 完成步2 + 推 175807（AVG 12632）")

# S7 进行中场景已播过后再点 175803 → 不重播 AVG 12631，直接完成步2
c = FakeConn(pending=2, completed=1, fired=[175826, 175829],
             ps_fired=2, ps_at=0)
assert Q.on_district_marker(c, 175803) is True
q = c.state["quests"]["758"]
assert q["completed_step"] == 2 and q["pending_step"] == 0, q
assert [1, 175830] in triggers(c), c.pushes
assert [1, 175829] not in triggers(c), c.pushes
print("S7 OK：场景已播后点 175803 → 完成步2 + 播 175830（不重播 12631）")

print("ALL OK")
