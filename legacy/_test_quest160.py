# -*- coding: utf-8 -*-
"""一次性功能测试：quest 160「クロスベル市内の地図作成」步骤机。

回归用例（实机 2026-10-10 22:21 用户报"第 1 步剧情播两遍后卡死"）：
点光点 → complete_step + 推完成场景（116026/AVG 12037）→ 记账 →
AVG 播完客户端发回推进触发器（116027）→ set_step(2) 时**不得**再补播
116026（否则客户端第二遍播完判重复完成直接 return、不走 OnAvgFinish
→ 输入锁死，只能重启客户端）。

同时对照：未记账时（102 单层 mock 的兜底语义）补播仍要工作。
全部用假 conn 跑，不碰真实 save_state.json（persist 被打桩）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import handlers as H
import quests as Q
import rpc_ids as R


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


Q.persist = lambda conn: None


def scene_pushes(conn, tid):
    return [p for p in conn.pushes
            if p[0] == R.C_TRIGGER and p[1] == [[512], [1, tid]]]


# ---- 链路：每步 = 点光点 → 完成场景 → 客户端发回推进触发器 -----------------
# design 对照（表导出）：
#   n=1: 光点 116002 | 场景 116026(AVG 12037) | 推进 116027
#   n=2: 光点 116003 | 场景 116028(AVG 12038) | 推进 116029
chain = [
    (116002, 116026, 116027, 1, 2),
    (116003, 116028, 116029, 2, 3),
]

# 先确认设计表链条与用例假设一致
for ev, scene, adv, n, nxt in chain:
    assert D.scene_trigger_for_step(160, n) == scene, (n, scene)
    assert D.advance_trigger_id(160, n) == adv, (n, adv)

c = FakeConn({"quests": {"160": {"id": 160, "status": 3, "completed_step": 0,
                                 "pending_step": 1}},
              "fired_interact_triggers": []})

for ev, scene, adv, n, nxt in chain:
    # 1) 点光点 → 530 CompleteStep(n) + 推完成场景（恰好一次）+ 记账
    H.h_exploration(c, [[32], [ev]], [], [], [[]])
    q = c.state["quests"]["160"]
    assert q["completed_step"] == n and q["pending_step"] == 0, q
    assert len(scene_pushes(c, scene)) == 1, "场景应推且只推一次: %s" % scene
    assert scene in c.state["fired_interact_triggers"], \
        "场景必须记账（否则换步补播会重复推）: %s" % scene
    # 2) AVG 播完，客户端发回推进触发器 → set_step(n+1)，不得再补播场景
    H.h_trigger(c, [[256], [adv]], [], [], [])
    q = c.state["quests"]["160"]
    assert q["pending_step"] == nxt, q
    assert len(scene_pushes(c, scene)) == 1, \
        "第 %s 步场景被换步补播重复推送（22:21 卡死 bug 回归）" % n
    assert c.pushes[-1] == (R.C_TRIGGER, [[512], [1, adv]], None, None), \
        "推进触发器应回正常 ACK: %s" % (c.pushes[-1],)
print("quest160 step machine OK: scenes pushed exactly once (n=1,2)")

# ---- 反例对照：没记账时补播仍要工作（102 单层 mock 的兜底语义） -----------
c2 = FakeConn({"quests": {"160": {"id": 160, "status": 3, "completed_step": 1,
                                  "pending_step": 0}},
               "fired_interact_triggers": []})
Q.set_step(c2, 160, 2)
assert len(scene_pushes(c2, 116026)) == 1, \
    "无板承载且未记账时应补播（兜底行为不能退化）"
print("fallback replay kept OK")

print("ALL OK")
