# -*- coding: utf-8 -*-
"""553 至高のジェラート 步4：点ミスラ店光点要先播分支品尝场景。

2026-10-20 用户实报"少了好几段剧情动画"：旧通用路径在点 155305 时直接
执行尾触发器 155342（推进第5步），把 12419/12420/12421（38-43帧）跳掉。
这里锁住：先 complete_step(4) 建 Ctype3 窗口，再播所选分支的
155339/155340/155341；尾 155342 回来后才进第5步。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D      # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, branch=None, active=None):
        self.state = {
            "quests": {
                "553": {"id": 553, "status": 3, "completed_step": 3,
                        "pending_step": 4, "pending_step_data": {}},
            },
            "dungeon_instance": 0,
        }
        if branch:
            self.state["q553_branch"] = branch
        for sq in (active or []):
            self.state["quests"][str(sq)] = {
                "id": sq, "status": 3, "completed_step": 0,
                "pending_step": 1, "pending_step_data": {}}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


fired = []
orig_scene = D.fire_scene
orig_exec = D.exec_trigger
D.fire_scene = lambda conn, tid, *a, **k: fired.append(int(tid)) or True
D.exec_trigger = lambda conn, tid, *a, **k: fired.append(int(tid))


def marker(branch, active, want_tid, want_avg):
    global fired
    fired = []
    c = FakeConn(branch=branch, active=active)
    assert Q.on_district_marker(c, 155305) is True
    q = c.state["quests"]["553"]
    assert q["completed_step"] == 4 and q["pending_step"] == 0, q
    assert fired == [want_tid], fired
    assert (D.trigger(want_tid) or {}).get("_aAvgId") == want_avg
    print("Q553 OK：branch=%s active=%s -> 155305 先完成窗口再播 %s（AVG %s）"
          % (branch, active, want_tid, want_avg))
    return c


# 1) 选项3（ワサビ）→ 25324 → 155341 / AVG 12421
c3 = marker(25324, [25324], 155341, 12421)
# 2) 选项1（ロイヤルリーフ）→ 25322 → 155339 / AVG 12419
c1 = marker(25322, [25322], 155339, 12419)
# 3) 选项2（巨大ベルベリー）→ 25323 → 155340 / AVG 12420
c2 = marker(25323, [25323], 155340, 12420)
# 4) 旧档无 q553_branch：按活动子任务兜底
marker(None, [25324], 155341, 12421)

# 5) 尾 155342 回来 -> 第5步（最后一步=待公会报告）
c = c3
D.exec_trigger = orig_exec
D.exec_trigger(c, 155342)
q = c.state["quests"]["553"]
assert q["completed_step"] == 5 and q["pending_step"] == 0, q
print("Q553b OK：尾 155342 -> 553 第5步完成（待公会报告）")

D.fire_scene = orig_scene
print("ALL OK")
