# -*- coding: utf-8 -*-
"""③⁷⁹l quest 302 修复自测（2026-10-18）。

用户实报：
  1. 第二步没播放剧情就下一步了；
  2. 第五步卡住，点了好几次才下一步；
  3. 中间有一步右下角跳出"没有调查必要"的对话（AVG 29024 首句）。

数据考证（webroot/data/data_avg_data_*.unity3d）：
  AVG 10053（trigger 130230）尾 130231 → 步3；
  AVG 10201（50099，Ctype2 步5）尾 60301 = 战斗（mob 1505/scene 215）；
  AVG 10202（50100/130210）尾 60302 = 战斗（mob 1506/scene 215）；
  AVG 10203（50101/130211）尾 130235 → AVG 29024
  「これ以上調べる必要はなさそうだな」→ 59922 回城。

修复：
  * (302,2) 点光点 53203 → complete_step(2) + 播 130230（AVG 10053）；
  * 302 加入 PENDING_SCENE_QUESTS：步5 → 50099，步6 → 50100；
  * STORY_BATTLE_CHECK 加 60301/60302 → 302：战后补 130210/130211；
    130210 的 AVG 与步6进行中场景同段 → 预记账防双播；
  * _fire_done_scene_without_plate 跳过 (302,7)/(302,9) 的链内场景。

覆盖：
  Q1 53203 + pending2 → 530 CompleteStep(2) + [1,130230]，窗口正确；
  Q2 点 53205（pending5）→ 推 [1,50099]，不推进；
  Q3 set_step(302,6) → 推 [1,50100]；
  Q4 after_story_battle(60301) → [1,130210]，且不推 50100（防双播）；
  Q5 after_story_battle(60302) → [1,130211]，步 7；
  Q6 _fire_done_scene_without_plate(302,7/9) 不推任何场景；
  Q7 STORY_BATTLE_CHECK 映射存在；
  Q8 步1 进行中场景与完成场景同 AVG → 推场景后补完成窗口；
  Q9-Q12 2026-10-26 "剧情战斗打了两遍"：结算→收尾链窗口内点光点
    不重播 50099；窗口结束后可正常补播；收尾结束清除标记。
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

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def triggers(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [512]:
            out.append(u32[1])
    return out


def quest_pushes(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] and u32[0][0] != 512:
            out.append((u32[0][0], u32[1]))
    return out


def qstate(pending, completed, status=3):
    return {"quests": {"302": {"id": 302, "status": status,
                               "pending_step": pending,
                               "completed_step": completed,
                               "pending_step_data": {}}},
            "scene_last_ts": 0}


# Q1 步2：点光点 53203 -> CompleteStep(2) + 播 130230
c = FakeConn(qstate(2, 1))
assert Q.on_district_marker(c, 53203) is True
assert triggers(c) and triggers(c)[-1] == [1, 130230], c.pushes
q = c.state["quests"]["302"]
assert q["pending_step"] == 0 and q["completed_step"] == 2, q
assert q["status"] == 3, q
assert (530, [302, 2]) in quest_pushes(c), c.pushes
print("Q1 步2 -> 530 CompleteStep(2) + 播 130230（AVG 10053）OK")

# Q2 步5：点光点 53205 -> 推进行中场景 50099，不推进
c = FakeConn(qstate(5, 4))
assert Q.on_district_marker(c, 53205) is True
assert [1, 50099] in triggers(c), c.pushes
q = c.state["quests"]["302"]
assert q["pending_step"] == 5, q
print("Q2 步5 点光点 -> 播 50099（AVG 10201 → 战斗 60301），步数不变 OK")

# Q3 进入步6 -> 推进行中场景 50100
c = FakeConn(qstate(5, 4))
Q.set_step(c, 302, 6)
assert [1, 50100] in triggers(c), c.pushes
print("Q3 进入步6 -> 播 50100（AVG 10202 → 战斗 60302）OK")

# Q4 第一战胜利 -> 130210（AVG 10202 + 步6），且不重复推 50100
c = FakeConn(qstate(5, 4))
Q.after_story_battle(c, 60301)
assert triggers(c) == [[1, 130210]], c.pushes
q = c.state["quests"]["302"]
assert q["pending_step"] == 6 and q["completed_step"] == 5, q
assert q.get("check_fired") == 5, q
assert [1, 50100] not in triggers(c), c.pushes
print("Q4 60301 战后 -> [1,130210]（AVG 10202 + 步6），不重推 50100 OK")

# Q5 第二战胜利 -> 130211（AVG 10203 + 步7）
c = FakeConn(qstate(6, 5))
Q.after_story_battle(c, 60302)
assert triggers(c) == [[1, 130211]], c.pushes
q = c.state["quests"]["302"]
assert q["pending_step"] == 7 and q["completed_step"] == 6, q
assert q.get("check_fired") == 6, q
print("Q5 60302 战后 -> [1,130211]（AVG 10203 + 步7）OK")

# Q6 步7/9 的补漏不再推链内场景（"没有调查必要"错位对话根因）
c = FakeConn(qstate(8, 7))
Q._fire_done_scene_without_plate(c, 302, 7)
Q._fire_done_scene_without_plate(c, 302, 9)
assert triggers(c) == [], c.pushes
print("Q6 步7/9 不再补播链内场景（50101/130241）OK")

# Q7 映射
assert Q.STORY_BATTLE_CHECK.get(60301) == 302
assert Q.STORY_BATTLE_CHECK.get(60302) == 302
print("Q7 STORY_BATTLE_CHECK 60301/60302 -> 302 OK")

# Q8 步1：进行中场景 130202 与完成场景 130226 同 AVG（10048）→ 推场景后
#    立刻 complete_step(1)，否则链尾 Ctype3 自查不过（实机三次
#    "can not trigger id 130227"）。
c = FakeConn(qstate(1, 0))
assert Q._fire_pending_scene(c, 302, 1) is True
assert [1, 130202] in triggers(c), c.pushes      # 先播场景（此时仍是 pending）
assert (530, [302, 1]) in quest_pushes(c), c.pushes
q = c.state["quests"]["302"]
assert q["pending_step"] == 0 and q["completed_step"] == 1, q
# ★ 2026-10-26（用户重玩 302："第一步的剧情动画播了2遍"）：进行中场景
#   130202 与完成场景 130226 是同一段 AVG 10048。只播一次，完成场景必须
#   记进"已播名单"，否则 set_step(2) 里的补播会再来一遍。
assert 130226 in (c.state.get("fired_interact_triggers") or []), c.state
c.pushes.clear()
Q.set_step(c, 302, 2)                 # 客户端 130227 尾触发器 → 第2步
assert [1, 130226] not in triggers(c), c.pushes
print("Q8 步1 进行中场景同 AVG -> 推 130202 后补 530 CompleteStep(1)，"
      "完成场景 130226 不重播 OK")


# Q9/Q10 2026-10-26 用户实报"剧情战斗打了两遍"：步5 的进行中场景 50099
#   已经在开战前播过，战斗胜利结算到收尾链（最长 5s）之间再点 53205，
#   不能重播 50099（否则 AVG 尾 60301 再开一场）。
import time as _time


def _q302_step5_fired():
    st = qstate(5, 4)
    st["quests"]["302"]["pending_scene_fired"] = 5
    st["quests"]["302"]["pending_scene_at"] = _time.time() - 999
    return st


# Q9 收尾链进行中（story_battle_clearing）→ 点光点不重播
c = FakeConn(_q302_step5_fired())
c.state["story_battle_clearing"] = 60301
assert Q.on_district_marker(c, 53205) is True
assert [1, 50099] not in triggers(c), c.pushes
print("Q9 结算→收尾链窗口内点 53205 -> 不重播 50099（不二次开战）OK")

# Q10 战斗已开未收尾（story_battle_trigger）→ 同样不重播
c = FakeConn(_q302_step5_fired())
c.state["story_battle_trigger"] = 60301
assert Q.on_district_marker(c, 53205) is True
assert [1, 50099] not in triggers(c), c.pushes
print("Q10 story_battle_trigger 占位中 -> 不重播 50099 OK")

# Q11 窗口结束后再点 -> 正常补播（读档/重进客户端的重来路径不能堵死）
c = FakeConn(_q302_step5_fired())
assert Q.on_district_marker(c, 53205) is True
assert [1, 50099] in triggers(c), c.pushes
print("Q11 窗口结束后点 53205 -> 正常补播 50099 OK")

# Q12 _after_story_battle 收尾后清掉窗口标记
import battle as B
c = FakeConn(qstate(5, 4))
c.state["story_battle_clearing"] = 60301
B._after_story_battle(c, 60301)
assert "story_battle_clearing" not in c.state, c.state
print("Q12 _after_story_battle 结束清除 story_battle_clearing OK")

print("ALL OK")
