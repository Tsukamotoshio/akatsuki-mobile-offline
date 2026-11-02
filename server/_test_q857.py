# -*- coding: utf-8 -*-
"""quest 857「公都地下水道のネズミ退治」故事层链自测（2026-10-20）。

用户实报："公都水道老鼠退治这个任务过了某一步之后卡住了…任务面板打不开"。

数据（quest_floor_map.json 65068_00000 → quests:[857]）：
  步3 完成场景 185730 / AVG 12724 → 尾 185731 → 步4
  步4 场景 185732 / AVG 12725 → 尾 185733 → 全部步骤完成（公会报告）
  ⚠️ 185733 的客户端自查是 Ctype3 步4（completed=4、无 pending）——
  播 12725 之前必须先 complete_step(4)（2026-10-20 实机："播完两段
  剧情动画后卡住了"就是漏了这一步）。
离线服没有故事层入口，进入 instance 22（公都地下水道）时由服务器驱动。

覆盖：
  R1 进入 instance 22、pending 3 → complete_step(3) + 推 185730；
  R2 步3 尾 185731 进入步4 → complete_step(4) + 推 185732；
  R3 进入时已在步4 → complete_step(4) + 推 185732；
  R4 不在 instance 22 → 不推任何剧情；
  R5 步3 开始不自动弹准备面板（1531 只由玩家主动触发）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q

Q.persist = lambda conn: None
Q._log = lambda msg: None
# 测试里把定时器改成同步执行
Q._q857_later = lambda conn, tid, delay: Q._q857_fire(conn, tid)


class FakeConn:
    def __init__(self, pending, completed, instance=22, fired=None):
        self.state = {
            "quests": {"857": {"id": 857, "status": 3,
                               "completed_step": completed,
                               "pending_step": pending,
                               "pending_step_data": {}}},
            "q857": {"step": pending},
            "dungeon_instance": instance,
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
assert D.scene_trigger_for_step(857, 3) == 185730
assert (D.trigger(185730) or {}).get("_aAvgId") == 12724
assert (D.trigger(185732) or {}).get("_aAvgId") == 12725

# R1 进入副本 22、pending 3
c = FakeConn(pending=3, completed=2)
Q.on_floor_ready_857(c)
q = c.state["quests"]["857"]
assert q["completed_step"] == 3 and q["pending_step"] == 0, q
assert [1, 185730] in triggers(c), c.pushes
print("R1 OK：进入地下水道 → 完成步3 + 推 185730（AVG 12724）")

# R2 步3 尾 185731 → 步4 时先完成步4 再推 185732（185730 已播过）
c = FakeConn(pending=0, completed=3, fired=[185730])
Q.set_step(c, 857, 4)
q = c.state["quests"]["857"]
assert q["completed_step"] == 4 and q["pending_step"] == 0, q
assert [1, 185732] in triggers(c), c.pushes
print("R2 OK：步4 开始 → 完成窗口(4) + 推 185732（AVG 12725）")

# R3 进入时已在步4（12725 已播/待播）→ 同样先完成步4
c = FakeConn(pending=4, completed=3, fired=[185730])
Q.on_floor_ready_857(c)
q = c.state["quests"]["857"]
assert q["completed_step"] == 4 and q["pending_step"] == 0, q
assert [1, 185732] in triggers(c), c.pushes
print("R3 OK：进入时 pending4 → 完成窗口(4) + 推 185732")

# R4 不在副本 22 → 不推
c = FakeConn(pending=3, completed=2, instance=99)
Q.on_floor_ready_857(c)
assert triggers(c) == [], c.pushes
print("R4 OK：不在公都地下水道 → 不推剧情")

# R5 步3 开始（城里）→ **不自动弹**出击准备面板（2026-10-20 20:07 用户：
#    "不用弹"——自动推送会让 panel_dungeon_prepare 与城镇 UI 半叠）。入口由
#    玩家主动走：探索地列表 section 1010 / 任务面板 857 点击（action 1531）。
c = FakeConn(pending=2, completed=1, instance=None)
Q.set_step(c, 857, 3)
assert [1, 1531] not in triggers(c), c.pushes
assert c.state["quests"]["857"]["pending_step"] == 3
assert not hasattr(Q, "_q857_open_prepare")
print("R5 OK：步3 开始不自动弹准备面板（1531 只由玩家主动触发）")

# R6 between-4（completed=4/pending=0）：上一轮 fired 残留了 185732 →
#    重进副本要清掉并补播 12725（实机 20:42"少播放一段剧情动画"）
c0 = FakeConn(pending=0, completed=4, fired=[185732])
Q._q857_unmark(c0, 185732)
assert 185732 not in c0.state["fired_interact_triggers"]
c = FakeConn(pending=0, completed=4, fired=[185726, 185728, 185730, 185732])
Q.on_floor_ready_857(c)
assert [1, 185732] in triggers(c), c.pushes
print("R6 OK：between-4 清残留 + 补播 185732（AVG 12725）")

# R7 重置 857 的关联表包含 185732（没有 _cQuestId 的故事触发器）
assert 185732 in Q._quest_trigger_ids(857)
print("R7 OK：reset 关联表包含 185732")

print("ALL OK")
