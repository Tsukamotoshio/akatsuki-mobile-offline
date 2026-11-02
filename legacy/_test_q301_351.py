# -*- coding: utf-8 -*-
"""③⁷⁹k 剧情修复自测（2026-10-17）。

用户实报：
  1. 異常事故の総合的調査(1) 第15步（鉱山町マインツ，客户端显示第14步）：
     点任务点没播剧情、直接下一步。
  2. 古戦場の調査協力 第1步没剧情；第2步点完卡死。

修复：
  * (301,15) 光点 53116 -> 先 complete_step(15)，再播 130156（AVG 20078），
    尾 130157 推第16步；
  * (351,1) 光点 135102 -> 先 complete_step(1)，再播 135127（AVG 22202），
    尾 135129 推第2步；
  * (351,2) 光点 135103 -> 播 50115（AVG 22205），尾 60351 开战斗
    （mob 1605 / scene 219）；胜利后 after_story_battle 补 135107
    （AVG 22206 + 全步完成）。这一步**不能** pre-complete（战后要靠
    pending=2 找 check 触发器）。
  * 实机 23:48:57 / 23:49:42：客户端播完 AVG 20078 后打印
    "OnAvgPlayComplete: can not trigger id 130157"。客户端
    CheckCompletedStep 要求 `!HasPendingStep() && Status==Pending &&
    CompletedStep==Step`（反编译 350944），当时 pending=15/completed=14
    不满足 -> 客户端拒绝上报，任务卡住。故 (301,15)/(351,1) 必须先
    complete_step 建窗口，再播 AVG。

覆盖：
  K1 301 pending15 + 光点 53116 -> 先 530 CompleteStep(15) 再推 130156，
     状态变为 pending=0/completed=15；
  K2 351 pending1 + 光点 135102 -> 先 530 CompleteStep(1) 再推 135127，
     状态变为 pending=0/completed=1；
  K3 351 pending2 + 光点 135103 -> 只推 50115，pending 保持 2；
  K3b 剧情战 60351 已开（story_battle_trigger 占位）-> 再点光点不重播；
  K3c 战败清占位后 -> 允许重新点光点接战；
  K3d 战斗中（in_battle）-> 忽略点击；
  K4 after_story_battle(60351) -> 推 135107，351 全部步骤完成，并清占位；
  K5 STORY_BATTLE_CHECK 映射存在。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def triggers(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [512]:
            out.append(u32[1])
    return out


def qstate(qid, pending, completed, status=3):
    return {"quests": {str(qid): {"id": qid, "status": status,
                                  "pending_step": pending,
                                  "completed_step": completed,
                                  "pending_step_data": {}}},
            "scene_last_ts": 0}


def quest_pushes(c):
    """S_QUEST 下行 cmd 序列（只取 cmd 号）。"""
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] and u32[0][0] != 512:
            out.append((u32[0][0], u32[1]))
    return out


# K1 301 第15步（鉱山町マインツ）
c = FakeConn(qstate(301, 15, 14))
assert Q.on_district_marker(c, 53116) is True
assert triggers(c) and triggers(c)[-1] == [1, 130156], c.pushes
q = c.state["quests"]["301"]
assert q["pending_step"] == 0 and q["completed_step"] == 15, q
assert q["status"] == 3, q
assert (530, [301, 15]) in quest_pushes(c), c.pushes
print("K1 301 第15步 -> 530 CompleteStep(15) + 播 130156（AVG 20078）OK")

# K2 351 第1步（クロスベル東口）
c = FakeConn(qstate(351, 1, 0))
assert Q.on_district_marker(c, 135102) is True
assert triggers(c) and triggers(c)[-1] == [1, 135127], c.pushes
q = c.state["quests"]["351"]
assert q["pending_step"] == 0 and q["completed_step"] == 1, q
assert q["status"] == 3, q
assert (530, [351, 1]) in quest_pushes(c), c.pushes
print("K2 351 第1步 -> 530 CompleteStep(1) + 播 135127（AVG 22202）OK")

# K3 351 第2步（太陽の砦）
c = FakeConn(qstate(351, 2, 1))
assert Q.on_district_marker(c, 135103) is True
assert triggers(c) and triggers(c)[-1] == [1, 50115], c.pushes
q = c.state["quests"]["351"]
assert q["pending_step"] == 2, q
n0 = len(triggers(c))
print("K3 351 第2步 -> 播 50115（AVG 22205 -> 战斗 60351），步数不变 OK")

# K3b 剧情战已开（60351 占位）——即使过了 30s 防连点窗口也不重播/重开
c.state["story_battle_trigger"] = 60351
c.state["scene_fire_ts"] = {}
assert Q.on_district_marker(c, 135103) is True
assert len(triggers(c)) == n0, triggers(c)
print("K3b 60351 已开 -> 再点 135103 不重播（实机 00:02:08 重复战）OK")

# K3c 战败（占位清除）后 -> 允许重新点光点接战
# （scene_last_ts 归零：真实重试在战败回场景之后，远超 8s 场景闸门）
c.state.pop("story_battle_trigger", None)
c.state["scene_fire_ts"] = {}
c.state["scene_last_ts"] = 0
assert Q.on_district_marker(c, 135103) is True
assert len(triggers(c)) == n0 + 1 and triggers(c)[-1] == [1, 50115]
print("K3c 战败后清占位 -> 允许重新接战 OK")

# K3d 战斗进行中（in_battle）-> 忽略点击
c.state["in_battle"] = True
c.state["scene_fire_ts"] = {}
n1 = len(triggers(c))
assert Q.on_district_marker(c, 135103) is True
assert len(triggers(c)) == n1, triggers(c)
c.state.pop("in_battle", None)
print("K3d in_battle -> 忽略重复点击 OK")

# K4 战斗胜利 -> 135107（AVG 22206 + 全步完成），并清掉战斗占位
assert Q.STORY_BATTLE_CHECK.get(60351) == 351, Q.STORY_BATTLE_CHECK
c = FakeConn(qstate(351, 2, 1))
c.state["story_battle_trigger"] = 60351
Q.after_story_battle(c, 60351)
assert triggers(c) and triggers(c)[-1] == [1, 135107], c.pushes
q = c.state["quests"]["351"]
assert q["completed_step"] == 3 and q["pending_step"] == 0, q
assert q.get("check_fired") == 2, q
assert "story_battle_trigger" not in c.state, c.state
print("K4 60351 战斗胜利 -> 135107，351 全部步骤完成 + 清占位 OK")

print("ALL OK")
