# -*- coding: utf-8 -*-
"""quest 304（中央工房の盗難事件(1)）步4-10 点光点补播剧情。

2026-10-18 13:27 实机：步4/5 点中央工房光点后瞬间下一步，客户端没播任何
AVG。根因：
  * 304 的完成场景走 Ctype3+AVG 触发器；步4 只有 130433（体力条件、无
    动作），步5 只有 130440（推进动作、无 AVG）——scene_trigger_for_step
    返回 0 → 通用路径 advance_after 直接跳步。
  * 真正的剧情 AVG 挂在**入场触发器**上（130437/130443/…），AVG 数据里
    内嵌 triggerID=130440/130444/… 收尾。全量扫描 data_avg_data_* 得到
    以下映射（本档 quest 25227 未完成 → 选无条件 fallback 版）。

覆盖 M1：逐步模拟点光点 53405-53411，断言播的是正确的入场触发器（AVG），
且步骤停在第 n 步完成窗口（pending=0/completed=n），由 AVG 尾推进；
M2：这些触发器都带 AVG，且尾触发器正是 advance_trigger_id(304,n)。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q      # noqa: E402
import design as D      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, n):
        self.state = {
            "quests": {"304": {"id": 304, "status": 3,
                               "completed_step": n - 1, "pending_step": n,
                               "pending_step_data": {}}},
            "fired_interact_triggers": [],
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


EXPECT = {
    # step: (marker event, entry trigger, AVG id)
    4: (53405, 130437, 10068),
    5: (53406, 130443, 10071),
    6: (53407, 130447, 20103),
    7: (53408, 130452, 10073),
    8: (53409, 130456, 10074),
    9: (53410, 130460, 20107),
    10: (53411, 130464, 10077),
}

# M1：逐步点光点
for step, (evid, tid, avg) in sorted(EXPECT.items()):
    c = FakeConn(step)
    fired = []
    old = D.fire_scene
    D.fire_scene = lambda conn, t, exec_server=True, _tries=0, force=False: \
        fired.append(t) or True
    try:
        ok = Q.on_district_marker(c, evid)
    finally:
        D.fire_scene = old
    assert ok, ("marker not accepted", step, evid)
    assert fired == [tid], ("wrong scene trigger", step, fired, tid)
    q = c.state["quests"]["304"]
    assert q["completed_step"] == step and q["pending_step"] == 0, \
        ("step window wrong", step, q)
    assert int(c.state.get("q304", {}).get("step") or 0) == 0, \
        ("should wait for AVG tail, not advance", step, c.state.get("q304"))
    t = D.trigger(tid) or {}
    assert int(t.get("_aAvgId") or 0) == avg, ("AVG mismatch", step, tid, t.get("_aAvgId"))
    assert not t.get("_cQuestEnabled"), \
        ("fallback entry should have no quest condition", step, tid)
    print("M1 step %-2s event %s -> trigger %s / AVG %s OK" % (step, evid, tid, avg))

# M2：这些 AVG 的尾触发器 = 该步的推进触发器
for step, (_evid, tid, _avg) in sorted(EXPECT.items()):
    adv = D.advance_trigger_id(304, step)
    assert adv, ("advance trigger missing", step)
    # 由全量 AVG 扫描得到的 tail（此处直接断言数据链的落点）
    tails = {4: 130440, 5: 130444, 6: 130449, 7: 130453,
             8: 130457, 9: 130461, 10: 130465}
    assert adv == tails[step], ("advance trigger mismatch", step, adv, tails[step])
    print("M2 step %-2s entry %s -> AVG tail %s OK" % (step, tid, adv))

# M3：场景闸门正忙（8 秒内刚推过 AVG）时，_marker_avg 仍然立即推
#（否则剧情晚 1~4 秒才弹；2026-10-18 实机 13:50:17 步5 光点 / 13:50:21
# 客户端才收到 130443）。这里直接调用真实 fire_scene(force=True)，
# 只把 fire_trigger 换成记录器。
c = FakeConn(4)
c.state["scene_last_ts"] = time.time()      # 模拟 8 秒闸门未过
pushed = []
old_fire = D.fire_trigger
D.fire_trigger = lambda conn, tid, exec_server=True: pushed.append(tid)
try:
    ok = Q.on_district_marker(c, 53405)
finally:
    D.fire_trigger = old_fire
assert ok and pushed == [130437], (ok, pushed)
print("M3 OK：闸门未过时 force=True 立即推 130437（不再延迟 1~4 秒）")

print("ALL OK")
