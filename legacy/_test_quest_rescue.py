# -*- coding: utf-8 -*-
"""2026-10-27 卡关兜底救援：quests.rescue / audit 自测。

覆盖：
  R1 pending 步 -> step 模式补完成窗口并推进；
  R2 between 态 -> step 模式继续推进；
  R3 soft 模式不推进步骤，只重推当前窗口；
  R4 audit 列出发中进行中任务；
  R5 未知任务/未接任务安全返回。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
Q._push_resync = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def q302(pending=2, completed=1, input_step=2, guard=True):
    state = {
        "quests": {"302": {"id": 302, "status": 3,
                           "completed_step": completed,
                           "pending_step": pending}},
        "q302": {"step": input_step},
    }
    if guard:
        state["post_battle_guard"] = {"302": 1}
    return FakeConn(state)


def qpush(c, cmd):
    return [u for m, u, s, st in c.pushes
            if u and u[0] and u[0][0] == cmd]


fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


# R1 pending 2 -> completed 2 + 进入第 3 步
c = q302()
res = Q.rescue(c, 302, "step")
q = c.state["quests"]["302"]
chk("R1 ok", res.get("ok") and res.get("mode") == "step", res)
chk("R1 guard cleared", "302" not in (c.state.get("post_battle_guard") or {}),
    c.state.get("post_battle_guard"))
chk("R1 completed 2", q.get("completed_step") == 2, q)
chk("R1 pending 3", q.get("pending_step") == 3, q)
chk("R1 pushed 530/528", bool(qpush(c, 530)) and bool(qpush(c, 528)),
    [u[0] for u in qpush(c, 530)] + [u[0] for u in qpush(c, 528)])

# R2 between 态（pending=0, completed=2）-> 推进第 3 步
c = q302(pending=0, completed=2, input_step=0, guard=False)
res = Q.rescue(c, 302, "step")
q = c.state["quests"]["302"]
chk("R2 ok", res.get("ok") and q.get("pending_step") == 3, q)

# R3 soft 不补完成窗口，只重推 528
c = q302()
res = Q.rescue(c, 302, "soft")
q = c.state["quests"]["302"]
chk("R3 no complete", q.get("pending_step") == 2
    and q.get("completed_step") == 1, q)
chk("R3 pushed 528", bool(qpush(c, 528)), [u[0] for u in c.pushes])
chk("R3 no 530", not qpush(c, 530), [u[0] for u in c.pushes])

# R4 audit
rows = Q.audit(q302())
row = rows[0] if rows else {}
chk("R4 audit", row.get("qid") == 302 and row.get("pending") == 2, row)
chk("R4 name text", isinstance(row.get("name"), str) and row.get("name"),
    row.get("name"))

# R5 unknown / not started
chk("R5 unknown", not Q.rescue(FakeConn(), 999999, "step").get("ok"))
chk("R5 not started", not Q.rescue(FakeConn(), 302, "step").get("ok"))

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
