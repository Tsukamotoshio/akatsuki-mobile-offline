# -*- coding: utf-8 -*-
"""考点开场 AVG 尾触发器丢失的恢复路径（2026-10-31 线上 callum521）。

现象：点 5003 → 服务器推 110226（AVG 10003）→ 客户端没有回报 110227
（日志无 110227、存档无 102）→ 「出击准备」面板不弹，玩家卡在城镇。

修复：EXAM_INTRO_RETRY_SECONDS 秒后再点 5003 = 直接执行 110227 的服务器
动作（接取 102 + 2s 后推 1001 准备面板），不再重播 AVG。

覆盖：
  E1 首次点击：推 110226，记 exam_intro，不接 102；
  E2 正常尾触发器 110227：接 102、清 exam_intro、推 1001；
  E3 30s 后再点：直接接 102 + 推 1001，且不重播 110226；
  E4 30s 内再点：忽略（防连点），不接 102；
  E5 exam_intro 在 SAVE_KEYS（重启/换连接后仍能恢复）。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def _base_state():
    return {
        "quests": {
            "101": {"id": 101, "status": 4, "completed_step": 1,
                    "pending_step": 0, "pending_step_data": {}},
        },
        "player_lv": 5,
    }


def _trigger_pushes(conn, tid):
    out = []
    for p in conn.pushes:
        u = p[1] or []
        if len(u) < 2:
            continue
        bucket = u[1]
        if len(bucket) >= 2 and int(bucket[1]) == int(tid):
            out.append(p)
    return out


def _started102(conn):
    return Q.started(conn, 102) or Q.done(conn, 102)


# E1 首次点击 → 播 AVG
c = FakeConn(_base_state())
Q.on_district_event(c, 5003)
assert not _started102(c), c.state.get("quests")
assert c.state.get("exam_intro"), c.state
assert float(c.state["exam_intro"]["fired_ts"]) > 0
assert _trigger_pushes(c, 110226), [p[1] for p in c.pushes]
print("E1 OK：首次点 5003 → 推 110226 + 记 exam_intro，不接 102")

# E2 客户端正常回 110227 → 接 102 + 清标记 + 推准备面板
old_delay = Q.EXAM_PANEL_DELAY
Q.EXAM_PANEL_DELAY = 0.05
d = FakeConn(_base_state())
Q.on_district_event(d, 5003)
D.exec_trigger(d, 110227)
assert _started102(d)
assert "exam_intro" not in d.state
time.sleep(0.25)
assert _trigger_pushes(d, 1001), [p[1] for p in d.pushes]
Q.EXAM_PANEL_DELAY = old_delay
print("E2 OK：110227 正常到达 → 102 接取 + 1001 准备面板，标记清除")

# E3 30s 后再点 5003 → 恢复路径（不重播 AVG）
old_delay = Q.EXAM_PANEL_DELAY
Q.EXAM_PANEL_DELAY = 0.05
e = FakeConn(_base_state())
Q.on_district_event(e, 5003)
e.state["exam_intro"]["fired_ts"] = time.time() - (Q.EXAM_INTRO_RETRY_SECONDS + 5)
e.state["scene_fire_ts"]["110226"] = time.time() - (Q.EXAM_INTRO_RETRY_SECONDS + 5)
e.pushes = []
Q.on_district_event(e, 5003)
assert _started102(e), e.state.get("quests")
assert "exam_intro" not in e.state
assert not _trigger_pushes(e, 110226), "恢复路径不应重播 AVG"
time.sleep(0.25)
assert _trigger_pushes(e, 1001), [p[1] for p in e.pushes]
Q.EXAM_PANEL_DELAY = old_delay
print("E3 OK：30s 后再点 5003 → 直接接 102 + 1001（不重播 110226）")

# E4 30s 内再点 → 防连点，不接 102
f = FakeConn(_base_state())
Q.on_district_event(f, 5003)
f.state["exam_intro"]["fired_ts"] = time.time() - 5
f.state["scene_fire_ts"]["110226"] = time.time() - 5
f.pushes = []
Q.on_district_event(f, 5003)
assert not _started102(f)
assert not f.pushes, f.pushes
print("E4 OK：30s 内重复点击被防连点忽略")

# E5 持久化键
assert "exam_intro" in Q.SAVE_KEYS
print("E5 OK：exam_intro 在 SAVE_KEYS（重启/换连接后可恢复）")

# E6 玩家不点光点、改为打开迷宫/探索界面 → 自动恢复
old_delay = Q.EXAM_PANEL_DELAY
Q.EXAM_PANEL_DELAY = 0.05
g = FakeConn(_base_state())
Q.on_district_event(g, 5003)
assert Q.recover_exam_intro(g) is False   # 30s 内不动
g.state["exam_intro"]["fired_ts"] = time.time() - (Q.EXAM_INTRO_RETRY_SECONDS + 5)
g.pushes = []
assert Q.recover_exam_intro(g) is True
assert _started102(g), g.state.get("quests")
assert "exam_intro" not in g.state
time.sleep(0.25)
assert _trigger_pushes(g, 1001), [p[1] for p in g.pushes]
Q.EXAM_PANEL_DELAY = old_delay
print("E6 OK：迷宫/探索界面请求 → 自动接 102 + 1001")

print("ALL OK")
