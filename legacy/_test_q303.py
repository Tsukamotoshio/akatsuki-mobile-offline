# -*- coding: utf-8 -*-
"""quest 303「ツァイス支部の応援要請(2)」步骤场景自测（2026-10-26）。

用户实报："蔡司的支援邀请 1/3 卡住""2/3 也卡住"。

数据考证（design_data + avg_graph）：
  303 步1 的 Ctype3 场景候选：
    130326 / AVG 10059 → 尾 126430（quest 264 步1 的推进触发器）
    130328 / AVG 20097 → 尾 130332（quest 303 步1 的推进触发器）★
  303 步2 的 Ctype3 场景候选：
    130329 / AVG 20098 → 尾 130338（quest 25224 步1）
    130330 / AVG 20099 → 尾 130339（quest 25225 步1）
    130331 / AVG 20100 → 尾 130340（quest 25226 步1）
    130333 / AVG 10060 → 尾 130334（quest 303 步2 的推进触发器）★
  旧实现取"第一个候选"→ 播了别的任务的共用场景；客户端播完自查尾触发器
  （别的任务已完成/不是当前任务）不上报 → 场景守卫挂 30s，玩家再点一次才
  靠 between 兜底推进（实机 20:54:55→20:56:32、20:56:34→…）。

修复：scene_trigger_for_step —— 首候选的 AVG 尾指向**别的任务**时，改选
"尾正好推进本任务本步"的候选。全表扫描只有 303 命中（其它共用场景没有
本任务候选，保持旧行为）。

覆盖：
  A1 303 步1/步2 选对场景（130328 / 130333），步3 无场景；
  A2 完整流程：53302 → 130328 → 尾 130332 → 步2；
     53303 → 130333 → 尾 130334 → 全部步骤完成（待公会报告）；
  A3 回归：264/302/307/656/104 的场景选择不变。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def triggers(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [512]:
            out.append(u32[1])
    return out


def qstate(pending, completed, status=3):
    return {"quests": {"303": {"id": 303, "status": status,
                               "pending_step": pending,
                               "completed_step": completed,
                               "pending_step_data": {}}},
            "scene_last_ts": 0}


# A1 场景选择
assert D.scene_trigger_for_step(303, 1) == 130328, \
    D.scene_trigger_for_step(303, 1)
assert D.scene_trigger_for_step(303, 2) == 130333, \
    D.scene_trigger_for_step(303, 2)
assert D.scene_trigger_for_step(303, 3) == 0
assert D.advance_trigger_id(303, 1) == 130327
assert D.advance_trigger_id(303, 2) == 130334
print("A1 OK：303 步1→130328（AVG 20097）、步2→130333（AVG 10060）、"
      "步3 无场景")

# A2 完整流程
c = FakeConn(qstate(1, 0))
assert Q.on_district_marker(c, 53302) is True
assert [1, 130328] in triggers(c), c.pushes
q = c.state["quests"]["303"]
assert q["completed_step"] == 1 and q["pending_step"] == 0, q
# 客户端播完 AVG 20097 → 尾 130332（步1→2）
D.exec_trigger(c, 130332)
assert q["pending_step"] == 2 and q["completed_step"] == 1, q
print("A2a OK：53302 → 130328/AVG 20097 → 尾 130332 → 第2步")

# 第2步：53303 → 130333/AVG 10060 → 尾 130334（最后一步=全部完成）
c.pushes.clear()
assert Q.on_district_marker(c, 53303) is True
assert [1, 130333] in triggers(c), c.pushes
assert q["completed_step"] == 2 and q["pending_step"] == 0, q
D.exec_trigger(c, 130334)
assert q["status"] == 3 and q["completed_step"] == 3 \
    and q["pending_step"] == 0, q
print("A2b OK：53303 → 130333/AVG 10060 → 尾 130334 → 全部步骤完成"
      "（待公会报告）")

# A3 回归：其它任务的场景选择保持旧行为
for qid, n, want in ((264, 1, 126431), (302, 9, 130240),
                     (307, 1, 130726), (656, 3, 165634),
                     (104, 2, 110428), (455, 3, 50063)):
    got = D.scene_trigger_for_step(qid, n)
    assert got == want, (qid, n, got, want)
print("A3 OK：264/302/307/656/104/455 场景选择不变")

print("ALL OK")
