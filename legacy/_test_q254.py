# -*- coding: utf-8 -*-
"""wa274 自测：quest 254 第3步场景后自动推进步4 + 回城 AVG 29024（125426）。"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import design as D  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def q254(completed=3, pending=0, status=3):
    return {"quests": {"254": {"id": 254, "status": status,
                               "completed_step": completed,
                               "pending_step": pending,
                               "pending_step_data": {}}}}


scenes = []
D.fire_scene = lambda conn, tid, **kw: (scenes.append(int(tid)),
                                        conn.pushes.append(("scene", int(tid))),
                                        True)[-1]

# ---- 1) 正常：completed=3/无 pending -> 步4 + 125426 ---------------------
c = C(q254(3, 0))
c.state["quest_scene_guard"] = {"254": {"step": 3, "avg": 22144, "ts": 0}}
Q.q254_after_step3_scene(c)
q = c.state["quests"]["254"]
# 125428 的 _aQuestStep=4 是最后一步 → 按既有规则记 completed=4、
# 无 pending（"待公会报告"），不是 pending4（见 ③⁷⁹m2）。
chk("1 step4 completed window",
    Q.completed_of(c, 254) == 4 and Q.pending_of(c, 254) == 0, q)
chk("1 125426 fired", 125426 in scenes, scenes)
chk("1 guard cleared", not (c.state.get("quest_scene_guard") or {}).get("254"),
    c.state.get("quest_scene_guard"))

# ---- 2) 已经在步4 -> 不重复 ---------------------------------------------
scenes[:] = []
c2 = C(q254(3, 4))
Q.q254_after_step3_scene(c2)
chk("2 pending4 no-op", scenes == [] and Q.pending_of(c2, 254) == 4,
    (scenes, c2.state["quests"]["254"]))

# ---- 3) 已完成 -> 不重复 -------------------------------------------------
scenes[:] = []
c3 = C(q254(4, 0, status=4))
Q.q254_after_step3_scene(c3)
chk("3 completed no-op", scenes == [] and Q.done(c3, 254),
    c3.state["quests"]["254"])

# ---- 4) 定时器：50025 开播 3 秒后自动执行 -------------------------------
scenes[:] = []
c4 = C(q254(3, 0))
Q.schedule_q254_return(c4)
time.sleep(3.6)
chk("4 timer advanced",
    Q.completed_of(c4, 254) == 4 and Q.pending_of(c4, 254) == 0,
    c4.state["quests"]["254"])
chk("4 timer fired AVG", 125426 in scenes, scenes)

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
