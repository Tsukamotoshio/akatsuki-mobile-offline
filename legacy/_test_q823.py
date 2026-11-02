# -*- coding: utf-8 -*-
"""quest 823「アイリ再び」重复播放/卡步自测（2026-10-20）。

用户实报："爱丽再临主线战斗过后播放剧情动画太慢了，而且会重复播放之后
就卡住了"。

数据链：
  步1 完成 182328 / AVG 107104 尾 60718（mob 1564 战斗）
  步2 进行中 182335 / AVG 107104（与步1完成同段，跳过）
  步2 check 182307 / AVG 107105 尾 182331 → 步3
  步2 完成场景 182330 / AVG 107105（与 check 同段！）
旧版 _play_next_check_scene 播 182307 后只记 fired=182307；尾 182331
推进步3 时 set_step → _fire_done_scene_without_plate(823,2) 按 tid 找不到
182330 → 又播一遍 107105；第二遍尾触发被判重复 → 任务停在步3。

修复：
  * _play_next_check_scene 记 check_fired=nxt（兄弟完成场景护栏）；
  * 60718 加入 FAST_STORY_BATTLE_DELAYS（1.5s）。

覆盖：
  A1 between 步1 → 补播 check 182307（AVG 107105）+ check_fired=2；
  A2 尾 182331 → set_step(3) 不再补播 182330（无重复）；
  A3 对照组：无 check_fired 时 _fire_done_scene_without_plate 会补 182330；
  A4 60718 战后延迟 1.5s。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q
import battle as B

Q.persist = lambda conn: None
Q._log = lambda msg: None


class FakeConn:
    def __init__(self, pending, completed, fired=None, check_fired=None):
        q = {"id": 823, "status": 3, "completed_step": completed,
             "pending_step": pending, "pending_step_data": {}}
        if check_fired is not None:
            q["check_fired"] = check_fired
        self.state = {"quests": {"823": q},
                      "fired_interact_triggers": list(fired or [])}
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
assert D.scene_trigger_for_step(823, 2) == 182330
assert (D.trigger(182330) or {}).get("_aAvgId") == 107105
assert (D.trigger(182307) or {}).get("_aAvgId") == 107105
assert D.pending_scene_trigger(823, 2) == 182335

# A1 between 步1 → 补播 check 182307 + check_fired=2
c = FakeConn(pending=0, completed=1, fired=[182328])
assert Q._play_next_check_scene(c, 823, 1) is True
q = c.state["quests"]["823"]
assert q["completed_step"] == 2 and q["pending_step"] == 0, q
assert int(q.get("check_fired") or 0) == 2, q
assert [1, 182307] in triggers(c), c.pushes
print("A1 OK：between 步1 → 完成步2 + 播 182307（AVG 107105）")

# A2 尾 182331 → set_step(3) 不再补 182330
Q.set_step(c, 823, 3)
assert [1, 182330] not in triggers(c), c.pushes
assert [1, 182307] in triggers(c), c.pushes
print("A2 OK：推进步3 不重复播 182330/AVG 107105")

# A3 对照组：没有 check_fired 时同一路径会补播 182330（证明护栏生效点）
c2 = FakeConn(pending=0, completed=2)
Q._fire_done_scene_without_plate(c2, 823, 2)
assert [1, 182330] in triggers(c2), c2.pushes
print("A3 OK：无 check_fired 时会补 182330（护栏作用点确认）")

# A4 60718 战后 1.5s
assert B._post_battle_delay(60718) == 1.5
print("A4 OK：60718 战后衔接 1.5s")

print("ALL OK")
