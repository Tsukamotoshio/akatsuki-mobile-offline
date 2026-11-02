# -*- coding: utf-8 -*-
"""2026-10-19 用户实报两项：

1) 20520《リジョンフード》の依頼(1) 应该在碧苔遺跡 BOSS 层最后的问号
   才触发完成；旧版 BOSS 未死也能点故事点 110000109（trigger 25020）。
2) 307 導力停止の異常事故(2) 中间几步（C区画故事点 53706）要点两下
   才能播放；第 9 步的 AVG 20137 + 战斗 60303 被整段跳过。

覆盖：
  A1 20520 故事点：本层 BOSS 未击破 → 忽略；击破后 → 播 AVG 24037
  B1 307 步 5：点光点 → 播场景 50056（AVG 20130）后自动推进步 6
  B2 307 步 9：点光点 → 只播 50102（AVG 20137，不预完成步 9）
  B3 战斗 60303 胜利 → 补推 check 130714（AVG 20138 + 步 10）
  C1 _avg_tail_less：20130/10120/20131/20136 无尾；20127 有选项；
     20137 有战斗尾 60303
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D      # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, quests=None, qstate=None):
        self.state = {"quests": quests or {}}
        if qstate:
            self.state.update(qstate)
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _q(qid, pending, status=3):
    return {str(qid): {"id": qid, "status": status,
                       "completed_step": max(0, pending - 1),
                       "pending_step": pending, "pending_step_data": {}}}


# ---- C1: AVG tail 判定 ----
for aid in (20130, 10120, 20131, 20136):
    assert Q._avg_tail_less(aid) is True, aid
assert Q._avg_tail_less(20127) is False, "20127 有选项，不能自动推进"
assert Q._avg_tail_less(20137) is False, "20137 尾 60303 = 战斗"
assert Q._avg_tail_less(0) is False
print("C1 OK: AVG tail 判定（4 段无尾 / 选项与战斗尾不抢推）")

# ---- B1: 307 步 5 点光点 → 场景 50056 + 自动推进 ----
fired = []
execd = []
_of = D.fire_trigger
_oe = D.exec_trigger
D.fire_trigger = lambda conn, tid: fired.append(int(tid))
D.exec_trigger = lambda conn, tid: execd.append(int(tid))
try:
    c = FakeConn(_q(307, 5))
    assert Q.on_district_marker(c, 53706) is True
    assert fired == [50056], fired
    assert execd == [130738], execd
    print("B1 OK: 307 步5 -> 场景 50056 + 自动 exec 130738（步6）")
finally:
    D.fire_trigger = _of
    D.exec_trigger = _oe

# ---- B2: 307 步 9 点光点 → 只播 50102（AVG 20137），不预完成 ----
scenes = []
_complete_calls = []
_o_fire_scene = D.fire_scene
_o_complete = Q.complete_step
D.fire_scene = lambda conn, tid, force=False: scenes.append((int(tid), bool(force)))
Q.complete_step = lambda conn, qid, n: _complete_calls.append((qid, n))
try:
    c9 = FakeConn(_q(307, 9))
    assert Q.on_district_marker(c9, 53706) is True
    assert scenes == [(50102, True)], scenes
    assert not _complete_calls, ("步9 不能预完成", _complete_calls)
    assert Q.pending_of(c9, 307) == 9
    print("B2 OK: 307 步9 -> 只播 AVG 20137（50102），pending 保持 9")
finally:
    D.fire_scene = _o_fire_scene
    Q.complete_step = _o_complete

# ---- B3: 战斗 60303 胜利 → 补推 check 130714 ----
fired2 = []
_o = D.fire_trigger
D.fire_trigger = lambda conn, tid: fired2.append(int(tid))
try:
    c9.state["story_battle_trigger"] = 60303
    ret = Q.after_story_battle(c9, 60303)
    assert fired2 == [130714], fired2
    assert ret == [(307, 130714)], ret
    assert c9.state.get("story_battle_trigger") is None
    print("B3 OK: 60303 胜利 -> check 130714（AVG 20138 + 步10）")
finally:
    D.fire_trigger = _o

# ---- A1: 20520 BOSS 层故事点必须先击破 BOSS ----
import dungeon as DG  # noqa: E402

fake_gs = types.ModuleType("game_server")
fake_gs.log = lambda *a, **k: None
sys.modules.setdefault("game_server", fake_gs)

scenes2 = []
_ = D.fire_scene
D.fire_scene = lambda conn, tid, force=False: scenes2.append((int(tid), bool(force)))
try:
    # 本层唯一 BOSS 未死
    c20 = FakeConn({}, {"dead_mobs": {}})
    old_cur = DG._cur_floor
    DG._cur_floor = lambda conn: "50951_00000"
    assert DG._fire_interact_trigger(c20, 110000109,
                                     {"trigger": 25020}) is False
    assert scenes2 == [], scenes2
    # BOSS 已击破
    c20.state["dead_mobs"] = {"50951_00000": ["101000193"]}
    assert DG._fire_interact_trigger(c20, 110000109,
                                     {"trigger": 25020}) is True
    assert scenes2 == [(25020, False)], scenes2
    print("A1 OK: BOSS 未死忽略 25020；击破后播 AVG 24037")
finally:
    D.fire_scene = _
    DG._cur_floor = old_cur

print("ALL OK")
