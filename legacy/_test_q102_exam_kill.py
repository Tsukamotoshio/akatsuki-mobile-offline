# -*- coding: utf-8 -*-
"""wa286 自测：quest 102 第 1 场考试魔獣击杀记账（回归修复）。

2026-10-26 实机：考试会场连打 3 只（100101/100102/100103）后第 1 步仍是
killed_mobs {'100101': 1}，蓝光点/第二层剧情全不播。

根因：`battle.push_end_reward` 先 `conn.state.pop("battle_mobs")` 再调
`_remove_dungeon_mob`；后者 2.5s 后 notify → `quests.on_kill(conn, None, 0)`
→ `int(None)` TypeError 被静默吞掉。第 1 步只走了通用 on_enemy_killed，
记 killed_mobs=1，110206「2×100101」永远不满足。

覆盖：
  K1 on_kill 第 1 窗口任意考试怪（group 101/102/103）→ killed_mobs 2 + 529
  K2 _remove_dungeon_mob 用传入的 mobs（即使 battle_mobs 已被 pop）→ 仍报 group
  K3 push_end_reward 在清 battle_mobs 之前把 mobs 交给 _remove_dungeon_mob
  K4 旧档补记 _heal_q102_first_kill：killed_mobs 1 → 2，幂等
  K5 补记不误触发（没打过 / 已进窗口 2 / 已完成）
"""
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import dungeon as D         # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa286"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


class NoopTimer:
    def __init__(self, *a, **kw):
        pass

    def start(self):
        pass

    def daemon(self):
        pass


def q102_pending1(km=1):
    return {
        "quests": {"102": {"id": 102, "status": 3, "completed_step": 0,
                           "pending_step": 1,
                           "pending_step_data": {
                               "killed_mobs": {"100101": km}}}},
        "dungeon_floor_idx": 0,
        "dungeon_instance": 12,
        "q102": {},
    }


def pushes529(c):
    return [p for p in c.pushes if p[1] and p[1][0] and p[1][0][0] == 529]


# ---- K1 on_kill：任意考试怪都按"第 1 场 = 2 只的量"记 ----
_orig_timer = Q.threading.Timer
Q.threading.Timer = NoopTimer
try:
    for g in (101, 102, 103):
        c = FakeConn(q102_pending1(km=0))
        c.state["quests"]["102"]["pending_step_data"] = {}
        Q.on_kill(c, g, 0, uid="uid%d" % g)
        ps = pushes529(c)
        assert len(ps) == 1, (g, c.pushes)
        assert '"100101":2' in ps[0][3][0][0], (g, ps[0][3])
        assert c.state["quests"]["102"]["pending_step_data"]["killed_mobs"] == {
            "100101": 2}, c.state["quests"]["102"]
finally:
    Q.threading.Timer = _orig_timer
print("K1 OK：group 101/102/103 第 1 窗口 → killed_mobs 2 + 529")

# ---- K2 _remove_dungeon_mob：battle_mobs 已清，用传入 mobs 仍报 group ----
captured = {}
_orig_on_kill = Q.on_kill
_orig_timer2 = threading.Timer
_orig_push_rm = D.push_remove_interact
_orig_gate = D.schedule_gate_push
_orig_sealed = D.maybe_open_sealed_gates
try:
    Q.on_kill = lambda conn, group, cls, is_arts=False, is_craft=False, \
        uid=None: captured.update(group=group, cls=cls, uid=uid)
    # 模拟旧顺序：battle_mobs 已被 pop，只把 mobs 作为参数传入
    c = FakeConn({
        "battle_won": True,
        "dungeon_mob_uid": "101000185",
        "dungeon_floor_idx": 0,
        "quests": {"102": {"id": 102, "status": 3, "completed_step": 0,
                           "pending_step": 1, "pending_step_data": {}}},
    })

    class RunTimer:
        def __init__(self, delay, fn, args=(), kwargs=None):
            self.delay, self.fn, self.args = delay, fn, args

        def start(self):
            if self.delay >= 2.5:       # notify
                self.fn(*self.args)

    threading.Timer = RunTimer
    D.push_remove_interact = lambda *a, **kw: None
    D.schedule_gate_push = lambda *a, **kw: None
    D.maybe_open_sealed_gates = lambda *a, **kw: None
    B._remove_dungeon_mob(c, {"group": 101, "cls": 0,
                              "roles": [100101]})
finally:
    Q.on_kill = _orig_on_kill
    threading.Timer = _orig_timer2
    D.push_remove_interact = _orig_push_rm
    D.schedule_gate_push = _orig_gate
    D.maybe_open_sealed_gates = _orig_sealed
assert captured == {"group": 101, "cls": 0, "uid": "101000185"}, captured
print("K2 OK：battle_mobs 已清时仍按传入 mobs 报 group 101")

# ---- K3 push_end_reward：先交 mobs 再清 battle_mobs ----
seen = {}
_orig_rm = B._remove_dungeon_mob
try:
    B._remove_dungeon_mob = lambda conn, mobs=None: seen.update(
        mobs=mobs, still=conn.state.get("battle_mobs"))
    c = FakeConn({
        "battle_mobs": {"group": 101, "cls": 0, "roles": [100101]},
        "dungeon_mob_uid": "101000185",
        "battle_won": True,
        "dungeon_floor_idx": 0,
    })
    B.push_end_reward(c)
finally:
    B._remove_dungeon_mob = _orig_rm
assert seen.get("mobs") and seen["mobs"].get("group") == 101, seen
assert seen.get("still"), ("battle_mobs 应仍在", seen)
assert "battle_mobs" not in c.state, c.state
print("K3 OK：push_end_reward 先交 mobs（group 101）再清 battle_mobs")

# ---- K4 旧档补记：killed_mobs 1 → 2，幂等 ----
Q.threading.Timer = NoopTimer
try:
    c = FakeConn(q102_pending1(km=1))
    assert Q._heal_q102_first_kill(c) is True
    ps = pushes529(c)
    assert len(ps) == 1 and '"100101":2' in ps[0][3][0][0], ps
    assert c.state["quests"]["102"]["pending_step_data"]["killed_mobs"] == {
        "100101": 2}
    assert c.state["q102"].get("first_kill_healed") is True
    assert Q._heal_q102_first_kill(c) is False
    assert len(pushes529(c)) == 1
finally:
    Q.threading.Timer = _orig_timer
print("K4 OK：旧档 killed_mobs 1 → 2，第二次调用不重复")

# ---- K5 补记边界：没打过 / 窗口 2 / 已完成 ----
Q.threading.Timer = NoopTimer
try:
    c0 = FakeConn(q102_pending1(km=0))
    c0.state["quests"]["102"]["pending_step_data"] = {}
    assert Q._heal_q102_first_kill(c0) is False
    c2 = FakeConn(q102_pending1(km=1))
    c2.state["quests"]["102"]["completed_step"] = Q.WIN_ARTS
    c2.state["quests"]["102"]["pending_step"] = 0
    assert Q._heal_q102_first_kill(c2) is False
    c3 = FakeConn(q102_pending1(km=1))
    c3.state["quests"]["102"]["status"] = 4
    assert Q._heal_q102_first_kill(c3) is False
finally:
    Q.threading.Timer = _orig_timer
print("K5 OK：没打过 / 已进窗口 2 / 已完成都不补记")

print("ALL OK（wa286 quest102 考试首战记账）")
