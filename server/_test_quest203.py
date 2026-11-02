# -*- coding: utf-8 -*-
"""功能测试（2026-10-16）：quest 203 水路段剧情链 + 10503 探索入口。

用户实报（2026-10-15 晚，两件事同一类根因——"光点点击把该走的内容跳了"）：
  * "女王生誕祭3要进地下水路时点了没反应"：203 第 5/6 步的进行中场景
    （50033/50089 = AVG 20041/20042）此前不在开白名单，点地下水路光点
    （52305＝王都地下水路・東区画，icon516）只 complete_step 推步、不播
    剧情；两场剧情战（強化猟兵）整段被跳过。
  * "巨石之岩任务没打探索地就直接跳对话完成了"：10503 的目的地光点
    40006（巨石の砦，ste=1）被当普通步骤点 complete_step 一步推完。

数据链（AVG triggerID 全扫描实锤，2026-10-16）：
  点 52305(步5 pending) → 50033 = AVG 20041 → 尾 60201（戦1＝ギルバート，mob1502/场景203）
  → 战后 STORY_BATTLE_CHECK 通用路径补 120310 = AVG 20042 + 进第 6 步
  → 尾 60202（戦2＝強化猟兵，mob1503/场景203）→ 战后补 120311 = AVG 20043
  + 进第 7 步 → 尾 120333 → AVG 20044 → 尾 120336 → AVG 29024 → 尾 59922
  （回城）。步 7 完成场景 = 120334（AVG 10030 → 尾 120335 → 第 8 步"報告"）。

防叠播：第 6 步的进入由 120310 自带 AVG 20042；set_step(6) 不得再自动推
50089（同段 AVG 播两次）→ 203 走 PENDING_SCENE_ON_CLICK（仅点光点时推）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design as D          # noqa: E402
import quests as Q          # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


Q.persist = lambda conn: None


def st203(pend, comp):
    return {"quests": {"203": {"id": 203, "status": 3, "completed_step": comp,
                               "pending_step": pend, "pending_step_data": {}}}}


def trig_pushes(c):
    return [p[1] for p in c.pushes if p[1] and p[1][0] == [512]]


# T1 数据与开关（2026-10-16 深夜修订：移除"点光点推进行中场景"）
# 用户实机"第 1 步卡住"（推 [1,120302] 客户端不播）→ ON_CLICK 清空；
# 恢复"点光点→完成步（窗口期）→推完成场景（C3+AVG）→客户端播→上报尾"。
assert Q.pending_scene_trigger(203, 5, on_click=True) == 0, \
    "203 不再走'点光点推进行中场景'（2026-10-16 实机卡死）"
assert Q.pending_scene_trigger(203, 6) == 0, "203 不得随 set_step 自动推"
# 步骤机映射（203 全步实查）：完成场景 = Ctype3+AVG；推进 = atype3
assert D.scene_trigger_for_step(203, 1) == 120326     # AVG 10027
assert D.scene_trigger_for_step(203, 2) == 120328     # AVG 10028
assert D.scene_trigger_for_step(203, 3) == 120330     # AVG 10029
assert D.scene_trigger_for_step(203, 4) == 50031      # AVG 20040
assert D.scene_trigger_for_step(203, 7) == 120334     # AVG 10030
assert D.advance_trigger_id(203, 1) == 120327         # →2（-3 体力）
assert D.advance_trigger_id(203, 4) == 120332         # →5
assert Q.STORY_BATTLE_CHECK.get(60201) == 203
assert Q.STORY_BATTLE_CHECK.get(60202) == 203
row = D.trigger(2003) or {}
assert row.get("_aPanelName") == "panel_dungeon_prepare" and \
    list(row.get("_aPanelParams") or [])[:2] == [15, 1003], row
print("T1 数据链/开关 OK（ON_CLICK 已清空；完成场景映射实查通过）")

# T2 步1 点光点 → 完成步（窗口期）+ 推完成场景 120326（AVG 10027 开场剧情）
c = FakeConn(st203(1, 0))
assert Q.on_district_marker(c, 52302) is True
q = c.state["quests"]["203"]
assert q["pending_step"] == 0 and q["completed_step"] == 1, \
    "点光点应完成第 1 步（窗口期）: %s" % q
assert [[512], [1, 120326]] in trig_pushes(c), trig_pushes(c)
assert [[512], [1, 120302]] not in trig_pushes(c), "不得再推进行中场景 120302"
print("T2 步1 点光点 → 完成窗 + 完成场景 120326（AVG 10027）OK")

# T3 步5 点光点 → 完成步 5（窗口期）→ 无完成场景/推进行 → advance_after
# 兜底 set_step(6)。与 21:14:10 实机日志逐字一致（"第 5 步完成（窗口期）
# → 第 6 步"）。不再推 50033（进行中场景）。
c = FakeConn(st203(5, 4))
assert Q.on_district_marker(c, 52305) is True
q = c.state["quests"]["203"]
assert q["completed_step"] == 5 and q["pending_step"] == 6, q
tp = trig_pushes(c)
assert [[512], [1, 50033]] not in tp, "不得推进行中场景 50033: %s" % tp
print("T3 步5 点光点 → 完成窗 + 进第 6 步（同 21:14 实机）OK")

# T4 战后补链：60201（戦1）→ 120310 → 第 6 步；且不得叠推 50089
c = FakeConn(st203(5, 4))
Q.after_story_battle(c, 60201)
q = c.state["quests"]["203"]
tp = trig_pushes(c)
assert q["pending_step"] == 6, q
assert [[512], [1, 120310]] in tp, tp
assert [[512], [1, 50089]] not in tp, "120310 自带 AVG 20042，50089 不得叠播: %s" % tp
print("T4 戦1 战后补链 120310 OK（无叠播）")

# T5 战后补链：60202（戦2 強化猟兵）→ 120311 → 第 7 步
c = FakeConn(st203(6, 5))
Q.after_story_battle(c, 60202)
q = c.state["quests"]["203"]
assert q["pending_step"] == 7, q
assert [[512], [1, 120311]] in trig_pushes(c), trig_pushes(c)
print("T5 戦2 战后补链 120311 OK")

# T5b 步7 点光点（公会 52306）→ 既有链路照常：推步 + 场景 120334
c = FakeConn(st203(7, 6))
assert Q.on_district_marker(c, 52306) is True
q = c.state["quests"]["203"]
assert q["completed_step"] == 7 and q["pending_step"] == 0, q
assert [[512], [1, 120334]] in trig_pushes(c), trig_pushes(c)
print("T5b 步7→8（120334/AVG 10030）OK")

# T6 10503 目的地光点 40006 → 进本（explore_qid + 面板），不推步不完成
c = FakeConn({"quests": {"10503": {"id": 10503, "status": 3, "completed_step": 0,
                                   "pending_step": 1, "pending_step_data": {}}}})
assert Q.on_district_marker(c, 40006) is True
assert c.state.get("explore_qid") == 10503, c.state.get("explore_qid")
q = c.state["quests"]["10503"]
assert q["pending_step"] == 1 and q["status"] == 3, "不得推步/完成: %s" % q
fired = [p[1][1] for p in trig_pushes(c)]
assert any(t == 2003 or (6001 <= t <= 6021) for t in fired), fired
print("T6 10503 目的地=进本 OK fired=%s" % fired)

# T7 对照：非探索任务不受影响（20513 交付点走原步骤机）
c = FakeConn({"quests": {"20513": {"id": 20513, "status": 3, "completed_step": 0,
                                   "pending_step": 1, "pending_step_data": {}}}})
assert Q.on_district_marker(c, 20527) is True
assert c.state["quests"]["20513"]["completed_step"] == 2
print("T7 对照 20513 原行为 OK")

print("ALL OK")
