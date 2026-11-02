# -*- coding: utf-8 -*-
"""③⁸⁹d 四项实报回归（2026-10-19）。

1) 403 防空訓練(3)：步3/4 的 check 触发器 140308/140309 自带 AVG
   （10346 / 10348），点光点 54304/54305 时应执行它（播剧情 + 推进），
   旧通用路径直接 advance_after → 整段剧情跳过。
2) 455 行方不明の学芸員：村口光点 145503 在**未进太陽の砦**时只能打开
   探索地列表（instance 19），不能在村外连点把 3→4→5→6 推完；进本后
   由 on_floor_ready_455 驱动（步2→3 + 50063/50065/50067/50109）。
3) 莉夏 S技先走到上次移动位置：player_pos_by_order / enemy_pos 必须
   每场战斗清零（旧值跨场残留 → 新战斗 203 的 move_to 用旧坐标）。
4) 459 手配魔獣：目标 100328 与楼层实际刷出的 100269 同 modelInfo；
   楼层偏置要按"同种"匹配（优先 51101_00001），击杀计数也要按同种计入。

覆盖：T1 403 步3；T2 403 步4；T3/T4/T4b/T4c 455 城镇一步步链
（步2→3、步3 双场景、步6 50109、战后 145511）；T5 战斗开始位置账本
清零；T6 459 偏置；T7 459 同种击杀计数；T8 目标同种不复制 6 只；
T9 每日 20012 偏置到两种怪同图；T10 非本 section 不参与；T11 两只怪
分居两图按剩余击杀轮转；T12 手配 > 每日、手配完成后每日接棒；
T13 池里无目标不崩、保持原抽签。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import dungeon as DG
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def qstate(qid, pending, completed, **extra):
    st = {"quests": {str(qid): {"id": qid, "status": 3,
                                "pending_step": pending,
                                "completed_step": completed,
                                "pending_step_data": {}}},
          "scene_last_ts": 0}
    st.update(extra)
    return st


def find(c, cmd):
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] and u32[0][0] == cmd:
            return u32
    return None


# ---- T1/T2 403 防空訓練(3) -------------------------------------------------
c = FakeConn(qstate(403, 3, 2))
assert Q.on_district_marker(c, 54304) is True
q = c.state["quests"]["403"]
assert q["pending_step"] == 4 and q["completed_step"] == 3, q
p = find(c, 512)
assert p and p[1] == [1, 140308], c.pushes
print("T1 403 步3 点 54304 -> AVG 10346(check 140308) + 步4 OK")

c = FakeConn(qstate(403, 4, 3))
assert Q.on_district_marker(c, 54305) is True
q = c.state["quests"]["403"]
assert q["pending_step"] == 5 and q["completed_step"] == 4, q
p = find(c, 512)
assert p and p[1] == [1, 140309], c.pushes
print("T2 403 步4 点 54305 -> AVG 10348(check 140309) + 步5 OK")

# ---- T3 455 城镇：步2 点 145503 -> 播 50062/AVG 12313 -> 尾推进步3 ----------
c = FakeConn(qstate(455, 2, 1, dungeon_instance=0))
called = []
Q._fire_explore_entry = lambda conn, inst: (called.append(inst) or 6008)
assert Q.on_district_marker(c, 145503) is True
assert called == [], called            # 不再跳副本
q = c.state["quests"]["455"]
assert q["completed_step"] == 2 and q["pending_step"] == 3, q
assert find(c, 512), "应推 50062/AVG 12313"
assert 50062 in (c.state.get("fired_interact_triggers") or []), \
    c.state.get("fired_interact_triggers")
print("T3 455 步2 -> 50062/AVG 12313 且无尾自动推进步3 OK")

# ---- T4 455 城镇：步3 -> 50063 + 50064 两段都播 ---------------------------
c = FakeConn(qstate(455, 3, 2))
assert Q.on_district_marker(c, 145503) is True
q = c.state["quests"]["455"]
assert q["completed_step"] == 3 and q["pending_step"] == 0, q
fired = c.state.get("fired_interact_triggers") or []
assert 50063 in fired and 50064 in fired, fired
assert find(c, 512), c.pushes
print("T4 455 步3 -> 50063 + 50064 双场景 OK")

# ---- T4b 455 步6：只推 50109，不 complete --------------------------------
c = FakeConn(qstate(455, 6, 5))
assert Q.on_district_marker(c, 145503) is True
q = c.state["quests"]["455"]
assert q["pending_step"] == 6 and q["completed_step"] == 5, q
p = find(c, 512)
assert p and p[1] == [1, 50109], c.pushes
print("T4b 455 步6 -> 50109/AVG 12317（不跳步，等 60452 战斗）OK")

# ---- T4c 455 战后 60452 -> 145511/步7 ------------------------------------
assert Q.after_story_battle(c, 60452) == [(455, 145511)], "战后补推 145511"
q = c.state["quests"]["455"]
assert q["pending_step"] == 7, q
print("T4c 455 战后 60452 -> 145511 + 步7 OK")

# ---- T5 战斗开始：位置账本清零 -------------------------------------------
c = FakeConn({"deploy": [62112], "bench": [],
              "player_pos_by_order": {"0": [3, 10]},
              "enemy_pos": {"1": [9, 9]},
              "dungeon_instance": None})
B.battle_input = lambda conn: "{}"
B.passive_inject = lambda conn: None
B.run_auto_battle(c, mobs={"roles": [100321], "uids": ["x"],
                           "group": 1, "lv": 1, "spds": [10]})
assert c.state.get("player_pos_by_order") == {}, c.state
assert c.state.get("enemy_pos") == {}, c.state
print("T5 新战斗清空 player_pos_by_order / enemy_pos OK")

# ---- T6 459 手配魔獣：楼层偏置按同 modelInfo -----------------------------
c = FakeConn(qstate(459, 1, 0, dungeon_instance=15))
assert DG._quest_mob_targets(c) == {100328}, DG._quest_mob_targets(c)
er = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "explore_runs.json"), encoding="utf-8"))
pools = er["5136"]["pools"]
picks = ["51101_00002"]
out = DG._bias_floor_picks(c, pools, picks)
assert out[0] == "51101_00001", out
print("T6 459 偏置 -> 51101_00001（同种 100269）OK")

# ---- T7 459 同种击杀计入 --------------------------------------------------
c = FakeConn(qstate(459, 1, 0, dungeon_section=5136))
assert Q.on_enemy_killed(c, [100269]) is True
km = c.state["quests"]["459"]["pending_step_data"]["killed_mobs"]
assert km.get("100328") == 1, km
print("T7 100269 击杀计入 100328 OK")

# ---- T8 459 目标同种也不参与"第一层复制 6 只" ---------------------------
assert DG._is_quest_mob_role(c, 100269) is True
assert DG._is_quest_mob_role(c, 100321) is False
print("T8 459 目标同种不复制 6 只 OK")

# ---- T9 ③⁹¹ 每日讨伐 20012：偏置选到同时有两种目标的变体 ------------------
c = FakeConn(qstate(20012, 1, 0, dungeon_section=5136))
assert DG._daily_mob_targets(c, 5136) == {100324, 100325}, \
    DG._daily_mob_targets(c, 5136)
pool_5136 = [list(er["5136"]["pools"][0])]
for start in ("51101_00001", "51101_00002", "51101_00003", "51101_00005"):
    out = DG._bias_floor_picks(c, pool_5136, [start])
    assert out[0] == "51101_00004", (start, out)
out = DG._bias_floor_picks(c, pool_5136, ["51101_00004"])
assert out[0] == "51101_00004", out
print("T9 每日讨伐 20012 偏置 -> 51101_00004（ウォリアー+シューター）OK")

# ---- T10 每日讨伐不在本 section 时不参与偏置 ------------------------------
assert DG._daily_mob_targets(c, 5001) == set(), "别的 section 不应命中"

# ---- T11 两只怪分居两图：按剩余击杀数先补缺口大的，做完自动转向 ----------
DG.FLOOR_MOBS["T_W"] = {"1": {"role": 100243}}   # ウォリアー 42073
DG.FLOOR_MOBS["T_S"] = {"2": {"role": 100244}}   # シューター 42077
try:
    c = FakeConn(qstate(20012, 1, 0, dungeon_section=5136))
    out = DG._bias_floor_picks(c, [["T_W", "T_S"]], ["T_S"])
    assert out[0] == "T_W", out            # 5 > 3，先补ウォリアー
    c.state["quests"]["20012"]["pending_step_data"] = {
        "killed_mobs": {"100324": 5}}       # ウォリアー已满
    out = DG._bias_floor_picks(c, [["T_W", "T_S"]], ["T_W"])
    assert out[0] == "T_S", out            # 只剩シューター → 自动转向
    print("T11 分居两图：剩余多者优先，做完转向另一只 OK")
finally:
    DG.FLOOR_MOBS.pop("T_W", None)
    DG.FLOOR_MOBS.pop("T_S", None)

# ---- T12 手配魔獣优先于每日；手配完成后每日接棒 --------------------------
DG.FLOOR_MOBS["T_H"] = {"1": {"role": 100269}}   # 459 目标同种 42139
DG.FLOOR_MOBS["T_D"] = {"2": {"role": 100244}}   # 20012 シューター 42077
try:
    st = qstate(459, 1, 0, dungeon_section=5136)
    st["quests"]["20012"] = {"id": 20012, "status": 3, "pending_step": 1,
                             "completed_step": 0, "pending_step_data": {}}
    c = FakeConn(st)
    out = DG._bias_floor_picks(c, [["T_H", "T_D"]], ["T_D"])
    assert out[0] == "T_H", out            # 手配优先
    c.state["quests"]["459"]["status"] = 4  # 手配完成
    out = DG._bias_floor_picks(c, [["T_H", "T_D"]], ["T_H"])
    assert out[0] == "T_D", out            # 每日接棒
    print("T12 手配 > 每日，手配完成后每日接棒 OK")
finally:
    DG.FLOOR_MOBS.pop("T_H", None)
    DG.FLOOR_MOBS.pop("T_D", None)

# ---- T13 目标怪池里一张图都没有：不崩、保持原抽签 ------------------------
DG.FLOOR_MOBS["T_X"] = {"1": {"role": 100321}}   # 无关怪
try:
    c = FakeConn(qstate(20012, 1, 0, dungeon_section=5136))
    out = DG._bias_floor_picks(c, [["T_X"]], ["T_X"])
    assert out == ["T_X"], out
    print("T13 池里无目标：不崩、保持原图 OK")
finally:
    DG.FLOOR_MOBS.pop("T_X", None)

# ---- T14 ③⁹³ 455 场景播放中重复点光点：不跳步/不乱序 ---------------------
# 步1 的 AVG 12311 有尾触发器 145527（有尾）→ 守卫应挡住重复点击
c = FakeConn(qstate(455, 1, 0))
assert Q.on_district_marker(c, 145502) is True
q = c.state["quests"]["455"]
assert q["completed_step"] == 1 and q["pending_step"] == 0, q
g = (c.state.get("quest_scene_guard") or {}).get("455")
assert g and g.get("step") == 1, c.state.get("quest_scene_guard")
assert Q.on_district_marker(c, 145502) is True
q = c.state["quests"]["455"]
assert q["completed_step"] == 1 and q["pending_step"] == 0, q
# 尾 145527 推进到第 2 步后；第 2 步 AVG 12313 无尾 → 自动推进第 3 步
Q.set_step(c, 455, 2)
assert Q.on_district_marker(c, 145503) is True
q = c.state["quests"]["455"]
assert q["completed_step"] == 2 and q["pending_step"] == 3, q
fired = c.state.get("fired_interact_triggers") or []
assert 50062 in fired, fired
print("T14 455 有尾场景守卫挡连点；无尾场景自动推进 OK")
print("T8 459 目标同种 100269 不复制 6 只 OK")

print("ALL OK")
