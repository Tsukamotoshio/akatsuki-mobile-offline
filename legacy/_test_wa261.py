# -*- coding: utf-8 -*-
"""wa261：quest102 第二战（アーツ击破）后不再立刻补播 20004。

2026-10-26 实机 01:35:28：窗口 2 的 20142 因战斗被客户端排队，第二战结束后
才播；服务器同时补播 50017/20004 → 两段 AVG 叠播，输入锁死，玩家只能撤退。
修：on_kill 窗口 2 只推 110228 进窗口 3，不再推 50017；20004 仍由教学板 /
蓝光点 / on_floor_ready_102 进本补播。

覆盖：
  R1 窗口 2 アーツ击破 → 不调用 50017，推 110228；
  R2 窗口 2 非アーツ击破 → 不推 110228，也不推场景；
  R3 窗口 3 击破 → 仍补播 50019（不受影响）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(step):
    return FakeConn({
        "quests": {"102": {"id": 102, "status": 3, "completed_step": step,
                           "pending_step": 0, "pending_step_data": {}}},
        "dungeon_floor_idx": 0,
        "dungeon_instance": 12,
        "q102": {},
    })


# ---- R1 窗口 2 アーツ击破 ----
c1 = make_conn(Q.WIN_ARTS)
scenes, triggers = [], []
_orig_scene = Q._fire_scene_if_unplayed
_orig_fire = Q.D.fire_trigger
Q._fire_scene_if_unplayed = lambda conn, tid, label="": scenes.append(tid)
Q.D.fire_trigger = lambda conn, tid: triggers.append(tid)
try:
    Q.on_kill(c1, 102, uid="101000285", is_arts=True)
finally:
    Q._fire_scene_if_unplayed = _orig_scene
    Q.D.fire_trigger = _orig_fire
assert scenes == [], ("第二战击破后不应补播 50017", scenes)
assert 110228 in triggers, ("应推 110228 进窗口 3", triggers)
print("R1 OK：窗口 2 アーツ击破 → 不补播 50017，推 110228")

# ---- R2 窗口 2 非アーツ击破 ----
c2 = make_conn(Q.WIN_ARTS)
scenes, triggers = [], []
Q._fire_scene_if_unplayed = lambda conn, tid, label="": scenes.append(tid)
Q.D.fire_trigger = lambda conn, tid: triggers.append(tid)
try:
    Q.on_kill(c2, 102, uid="101000285", is_arts=False)
finally:
    Q._fire_scene_if_unplayed = _orig_scene
    Q.D.fire_trigger = _orig_fire
assert scenes == [] and triggers == [], (scenes, triggers)
print("R2 OK：窗口 2 非アーツ击破 → 不推进、不补播")

# ---- R3 窗口 3 击破仍补播 50019 ----
c3 = make_conn(Q.WIN_CRAFT)
scenes, triggers = [], []
Q._fire_scene_if_unplayed = lambda conn, tid, label="": scenes.append(tid)
Q.D.fire_trigger = lambda conn, tid: triggers.append(tid)
try:
    Q.on_kill(c3, 103, uid="101000327", is_craft=True)
finally:
    Q._fire_scene_if_unplayed = _orig_scene
    Q.D.fire_trigger = _orig_fire
assert scenes == [50019], ("窗口 3 仍应补播 50019", scenes)
assert 110229 in triggers, triggers
print("R3 OK：窗口 3 击破 → 补播 50019 + 推 110229")

print("ALL OK")
