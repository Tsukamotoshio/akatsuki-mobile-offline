# -*- coding: utf-8 -*-
"""③⁸⁴ quest 656「月末の金曜日」剧情/战斗补全自测（2026-10-20）。

用户实报：2/7、4/7、5/7、7/7 的剧情动画没播。

数据链（design trigger 表 165626-165643）：
  步1 完成场景 165626 / AVG 12526 → 尾 165627 → 步2
  步2 进行中   165629 / AVG 12527 → 尾 60653（mob 1683 / scene 103 战斗）
  步2 完成场景 165630 / AVG 12528 → 尾 165631 → AVG 29024 + 步3
  步3 完成场景 165634 / AVG 12529 → 尾 165635 → 步4
       （同一步还有 165632 / AVG 29024 的通用离场场景，旧实现取它）
  步4 进行中   165637 / AVG 12530 → 尾 60654（mob 1684 战斗）
  步4 完成场景 165638 / AVG 12531 → 尾 165639 → AVG 29024 + 步5
  步5 完成场景 165642 / AVG 12532 → 尾 165643 → 步6
       （同一步还有 165640 / AVG 29024 通用场景）
  战斗后 check：165607（AVG 12528）、165609（AVG 12531）

覆盖：
  T1 场景选择：步3→165634、步5→165642，其余步不变；
  T2 进行中场景白名单：步2→165629、步4→165637，其余步 0；
  T3 set_step(656,2) 推 [1,165629]（不推进）；
  T4 set_step(656,4) 推 [1,165637]；
  T5 STORY_BATTLE_CHECK 60653/60654 → 656；
  T6 after_story_battle(60653) 补推 165607；60654 补推 165609；
  T7 链式多场景任务不受影响（302 步9→130240、307 步1→130726）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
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


def qstate(pending, completed, status=3):
    return {"quests": {"656": {"id": 656, "status": status,
                               "pending_step": pending,
                               "completed_step": completed,
                               "pending_step_data": {}}},
            "scene_last_ts": 0}


# T1 场景选择
assert D.scene_trigger_for_step(656, 1) == 165626
assert D.scene_trigger_for_step(656, 2) == 165630
assert D.scene_trigger_for_step(656, 3) == 165634, \
    D.scene_trigger_for_step(656, 3)
assert D.scene_trigger_for_step(656, 4) == 165638
assert D.scene_trigger_for_step(656, 5) == 165642, \
    D.scene_trigger_for_step(656, 5)
print("T1 OK：656 步3/步5 选中本任务剧情场景（12529/12532）")

# T2 进行中场景白名单
assert Q.pending_scene_trigger(656, 2) == 165629
assert Q.pending_scene_trigger(656, 4) == 165637
assert Q.pending_scene_trigger(656, 1) == 0
assert Q.pending_scene_trigger(656, 3) == 0
print("T2 OK：656 步2/步4 进行中场景已开")

# T3 set_step(2) 自动播 12527
c = FakeConn(qstate(1, 1))
Q.set_step(c, 656, 2)
assert [1, 165629] in triggers(c), c.pushes
print("T3 OK：进入步2 → 推 [1,165629]（AVG 12527）")

# T4 set_step(4) 自动播 12530
c = FakeConn(qstate(3, 3))
Q.set_step(c, 656, 4)
assert [1, 165637] in triggers(c), c.pushes
print("T4 OK：进入步4 → 推 [1,165637]（AVG 12530）")

# T5 战斗后补链映射
assert Q.STORY_BATTLE_CHECK.get(60653) == 656
assert Q.STORY_BATTLE_CHECK.get(60654) == 656
print("T5 OK：60653/60654 战斗映射到 656")

# T6 after_story_battle → check 触发器
c = FakeConn(qstate(2, 1))
c.state["q656"] = {"step": 2}
Q.after_story_battle(c, 60653)
assert [1, 165607] in triggers(c), c.pushes
assert c.state["quests"]["656"].get("check_fired") == 2
# AVG 12528 的尾 165631 是 Ctype3 步2：必须已推完成窗口（否则客户端
# "can not trigger id 165631"，实机 16:45:41）
assert c.state["quests"]["656"]["completed_step"] == 2, c.state["quests"]["656"]
assert c.state["quests"]["656"]["pending_step"] == 0, c.state["quests"]["656"]
c = FakeConn(qstate(4, 3))
c.state["q656"] = {"step": 4}
Q.after_story_battle(c, 60654)
assert [1, 165609] in triggers(c), c.pushes
assert c.state["quests"]["656"].get("check_fired") == 4
assert c.state["quests"]["656"]["completed_step"] == 4, c.state["quests"]["656"]
assert c.state["quests"]["656"]["pending_step"] == 0, c.state["quests"]["656"]
print("T6 OK：战后补推 165607/165609（AVG 12528/12531）")

# T6b 战后 check 已播同 AVG → set_step 的完成场景补播必须跳过（不能播两遍）
c = FakeConn(qstate(2, 1))
c.state["q656"] = {"step": 2}
Q.after_story_battle(c, 60653)
c.pushes = []
Q.set_step(c, 656, 3)
assert [1, 165630] not in triggers(c), c.pushes
c = FakeConn(qstate(4, 3))
c.state["q656"] = {"step": 4}
Q.after_story_battle(c, 60654)
c.pushes = []
Q.set_step(c, 656, 5)
assert [1, 165638] not in triggers(c), c.pushes
print("T6b OK：战后 check 场景不会被兄弟 tid 再补播一遍")

# T7 链式多场景的旧选择保持（不能选到链尾）
assert D.scene_trigger_for_step(302, 9) == 130240, \
    D.scene_trigger_for_step(302, 9)
assert D.scene_trigger_for_step(307, 1) == 130726, \
    D.scene_trigger_for_step(307, 1)
print("T7 OK：302 步9 / 307 步1 多段 AVG 链仍从链首播")

print("ALL OK")
