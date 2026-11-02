"""一次性交互（采掘/破坏箱）用完即抹 + 防重复 + 楼层重建重抹 —— 离线自测。

背景（2026-10-11 实机，用户报告"探索地一次性交互连点两次卡死"）：
  同一采掘点第二次交互时，客户端 SalvageHolder 队列为空，动画播完
  Display() 里 Dequeue 抛 InvalidOperationException -> 副本协程链断 ->
  整机静默卡死（网络线程照常心跳）。原版靠服务器在交互后推 REMOVE_INTERACT
  (514) 把交互物（连同面板按钮）从地图抹掉来杜绝第二次交互。

⚠️ 2026-10-11 傍晚更新（用户报"破坏箱音效不见了"）：514 从**立即**推改为
  **延迟**推（破坏箱 4s / 采掘 3s / 重复点击 1.5s）——箱子预制体的 TweenAudio
  带 _stopOnDisable=1 且音效 delay 0.5s 才开播，立即抹会把音效协程杀掉。
  本测试把 push_remove_later 替换成"记下排期"的假函数来断言（真实线程
  定时器不在测试里跑）；楼层重建的重抹（push_used_removals）仍是立即推。

本测试用的 uid/坐标 = 15:22/15:28 实机报文同款（floor 50001_00001：
  采掘 uid=103000268 kind=3 salvage=60001；破坏箱 uid=112000748 kind=12 box=5001）。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU
import quests as Q

Q.persist = lambda conn: None          # 测试不落盘

# 延迟移除 → 记录排期（不启真线程）
SCHED = []
DU.push_remove_later = lambda conn, uid, kind, delay=4.0: SCHED.append(
    (uid, kind, delay))


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def cmd_pushes(conn, head):
    return [(s32, strs) for _, _, s32, strs in conn.pushes
            if s32 and s32[0] and s32[0][0] == head]


def gold(conn):
    """items+currencies 快照（用于"没有重复发奖"断言）。"""
    return json.dumps([conn.state.get("items"), conn.state.get("currencies")],
                      sort_keys=True)


BASE = {"dungeon_section": 1002, "dungeon_floor_idx": 0, "quests": {}}
SALV_UID = 103000268
BOX_UID = 112000748

# ---- 1) 采掘第一次：515（成功）+ 排期抹除 + 记账 + 有发奖 ------------------
c = FakeConn(copy.deepcopy(BASE))
SCHED.clear()
DU.handler(c, [[2], [SALV_UID, 3, 15, 28]], [["0"]])
salv = cmd_pushes(c, DU.C_SALVAGE)
assert salv, "第一次应回 515"
assert salv[-1][1][0][0] == "60001", ("salvageId 不对", salv[-1])
assert not cmd_pushes(c, DU.C_REMOVE_INTERACT), "514 不应立即推（防砍动画/音效）"
assert SCHED and SCHED[-1] == (SALV_UID, 3, 1.5), \
    ("应排期延迟抹除（深夜10：3.0→1.5，动画刚完就抹）", SCHED)
assert DU.interact_used(c, SALV_UID), "应记账为已用"
assert gold(c) != json.dumps([None, None], sort_keys=True), "第一次应发奖"
print("§1 采掘第一次 OK：515 + 排期 514(1.5s) + 记账, items=%s"
      % json.dumps(c.state.get("items")))

# ---- 2) 采掘第二次（连点）：不再发奖, 且再排一次短延迟 514 ----------------
before = gold(c)
c.pushes.clear()
SCHED.clear()
DU.handler(c, [[2], [SALV_UID, 3, 15, 30]], [["0"]])
assert cmd_pushes(c, DU.C_SALVAGE), "第二次也要回 515（弹一句空结果）"
assert gold(c) == before, "第二次绝不能重复发奖"
assert not cmd_pushes(c, DU.C_REMOVE_INTERACT), "第二次也不应立即推 514"
assert SCHED and SCHED[-1] == (SALV_UID, 3, 1.5), ("第二次应排短延迟", SCHED)
print("§2 采掘第二次 OK：零发奖 + 排期 514(1.5s)")

# ---- 3) 楼层重建重抹（open_story_gates 是楼层就绪/战斗回来的统一重推点）---
c.pushes.clear()
DU.open_story_gates(c)
r = cmd_pushes(c, DU.C_REMOVE_INTERACT)
assert r and json.loads(r[-1][1][0][0])[0][0] == SALV_UID, ("重建后应重抹", r)
n = DU.push_used_removals(c)
assert n == 1, ("push_used_removals 应返回 1", n)
print("§3 楼层重建重抹 OK（重建走立即推，与设计一致）")

# ---- 4) 破坏箱：一次用掉；第二次回"无内容"(success=1/type=0) 且零发奖 ----
# ③⁷⁹j：success 必须恒 "1"——客户端 BreakBoxCtrler.OnInteractAnimeFinish
# 只在 Success 为真时减 _interactCount；回 "0" 会把计数永久卡 +1，
# 采集圆盘从此点不动。无内容用 type=0（DefaultBreakBoxRequestHandler 静默）。
c2 = FakeConn(copy.deepcopy(BASE))
SCHED.clear()
DU.handler(c2, [[2], [BOX_UID, 12, 8, 55]], [["0"]])
box = cmd_pushes(c2, DU.C_BREAK_BOX)
assert box, "第一次应回 278"
assert DU.interact_used(c2, BOX_UID)
assert not cmd_pushes(c2, DU.C_REMOVE_INTERACT), "箱 514 不应立即推"
assert SCHED and SCHED[-1] == (BOX_UID, 12, 4.0), ("箱应排期 4s 抹除", SCHED)
gold1 = gold(c2)
c2.pushes.clear()
SCHED.clear()
DU.handler(c2, [[2], [BOX_UID, 12, 8, 55]], [["0"]])
box2 = cmd_pushes(c2, DU.C_BREAK_BOX)
assert box2 and box2[-1][1][0][0] == "1", ("第二次必须 success=1", box2)
assert box2[-1][1][0][1] == "0", "第二次 disp_type 必须是 0（无内容）"
assert gold(c2) == gold1, "箱第二次绝不能重复发奖"
assert SCHED and SCHED[-1] == (BOX_UID, 12, 1.5), ("第二次应排短延迟", SCHED)
print("§4 破坏箱 用掉+防重复 OK：首击排期 514(4s)、连点排期 514(1.5s)")

# ---- 5) 离开副本 / 通关清账：重进节点重刷（与 dead_mobs 同款语义） --------
DU.push_exit(c2)
assert not DU.interact_used(c2, BOX_UID), "push_exit 后记账应清空"
DU.clear_used_interacts(c)
assert not DU.interact_used(c, SALV_UID), "clear_used_interacts 后应清空"
print("§5 清账 OK")

print("ALL OK")
