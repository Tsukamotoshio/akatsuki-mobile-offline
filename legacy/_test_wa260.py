# -*- coding: utf-8 -*-
"""wa260：quest 102 第 1 战怪在窗口 2 不再被「普攻/战技无效」误伤。

2026-10-26 实机：第 1 战打赢后窗口进 2；服务器重启/离开副本让同一只静态怪
重新长出来。玩家再进本遇到它时，普通攻击/战技全被弹开（用户："quest 102
第 1 战普通攻击和战技无效"）。

修：
  * on_kill 窗口 1 记下 first_uid（q102，SAVE_KEYS 跨重启）；
  * battle._quest_arts_only 对 first_uid 放行（见 _test_damage.py D4c）；
  * on_floor_ready_102 在窗口 2 进本补播 50017/AVG 20004，提示用アーツ。

覆盖：
  Q1 on_kill（窗口 1）记录 first_uid；
  Q2 advance_window 1→2/3 不清掉 first_uid；
  Q3 窗口 2 进考试本（instance 12）补播 50017；
  Q4 非考试本（instance 5001）不补播；
  Q5 已播过（fired 记账）时不重复补播。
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


class _NoTimer:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass


# ---- Q1 on_kill 窗口 1 记录 first_uid ----
c = FakeConn({
    "quests": {"102": {"id": 102, "status": 3, "completed_step": 0,
                       "pending_step": 1, "pending_step_data": {}}},
    "dungeon_floor_idx": 0,
    "dungeon_instance": 12,
    "q102": {},
})
_orig_timer = Q.threading.Timer
Q.threading.Timer = _NoTimer
try:
    Q.on_kill(c, 101, uid="101000185")
finally:
    Q.threading.Timer = _orig_timer
assert c.state["q102"].get("first_uid") == "101000185", c.state.get("q102")
print("Q1 OK：on_kill 窗口 1 记录 first_uid=101000185")

# ---- Q2 advance_window 不清 first_uid ----
Q.advance_window(c, 102, Q.WIN_ARTS)
assert c.state["q102"].get("first_uid") == "101000185", c.state.get("q102")
assert Q.window_of(c, 102) == Q.WIN_ARTS
print("Q2 OK：advance_window 1→2 后 first_uid 保留")

# ---- Q3 窗口 2 进考试本补播 50017 ----
c3 = FakeConn({
    "quests": {"102": {"id": 102, "status": 3, "completed_step": 2,
                       "pending_step": 0, "pending_step_data": {}}},
    "dungeon_instance": 12,
    "dungeon_floor_idx": 0,
    "fired_interact_triggers": [],
})
_orig_fire = Q._fire_scene_if_unplayed


def _fake_fire(conn, tid, label=""):
    fired = conn.state.setdefault("fired_interact_triggers", [])
    if tid in fired:
        return False
    fired.append(tid)
    calls.append(tid)
    return True


calls = []
Q._fire_scene_if_unplayed = _fake_fire
try:
    Q.on_floor_ready_102(c3)
finally:
    Q._fire_scene_if_unplayed = _orig_fire
assert calls == [50017], calls
print("Q3 OK：窗口 2 进考试本补播 50017")

# ---- Q4 非考试本不补播 ----
c4 = FakeConn({
    "quests": {"102": {"id": 102, "status": 3, "completed_step": 2,
                       "pending_step": 0, "pending_step_data": {}}},
    "dungeon_instance": 5001,
    "dungeon_floor_idx": 0,
    "fired_interact_triggers": [],
})
calls = []
Q._fire_scene_if_unplayed = _fake_fire
try:
    Q.on_floor_ready_102(c4)
finally:
    Q._fire_scene_if_unplayed = _orig_fire
assert calls == [], calls
print("Q4 OK：非考试本不补播")

# ---- Q5 已播过不重复 ----
c5 = FakeConn({
    "quests": {"102": {"id": 102, "status": 3, "completed_step": 2,
                       "pending_step": 0, "pending_step_data": {}}},
    "dungeon_instance": 12,
    "dungeon_floor_idx": 0,
    "fired_interact_triggers": [50017],
})
calls = []
Q._fire_scene_if_unplayed = _fake_fire
try:
    Q.on_floor_ready_102(c5)
finally:
    Q._fire_scene_if_unplayed = _orig_fire
assert calls == [], calls
print("Q5 OK：50017 已播过时不重复")

print("ALL OK")
