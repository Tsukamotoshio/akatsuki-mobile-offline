"""一次性功能测试：探索地入口（45005 -> quest 10505 -> 出击准备 -> 摸球完成）。"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU
import handlers as H
import quests as Q

Q.persist = lambda conn: None          # 测试不落盘


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))
# 自带夹具（2026-10-10：现场存档换成新档后，测试不再依赖它）：
# 10505 已完成（§1b 用；§1 再把它删掉测"首次接取"路径）
real = {"quests": {"10505": {"id": 10505, "status": 4, "completed_step": 1,
                             "pending_step": 0, "pending_step_data": {}}}}

# ---- 1) 客户端点探索地 -> [4][1] + 接 quest + 推探索地列表 ----------------
# 真实存档里 10505 已经完成（status 4）—— 先删掉，测"首次接取"路径
base = copy.deepcopy(real)
base.get("quests", {}).pop("10505", None)
c = FakeConn(base)
H.h_exploration(c, [[32], [45005]], [], [], [[]])
cmds = [(u32[0][0] if u32 and u32[0] else None,
         u32[1] if u32 and len(u32) > 1 else None,
         s32[0][0] if s32 and s32[0] else None) for _, u32, s32, _ in c.pushes]
print("push cmds:", [(x[0], x[1]) for x in cmds])
assert any(x[0] == 4 for x in cmds), "缺 [4][1] 事件应答"
assert any(x[0] == 513 for x in cmds), "缺 quest Start(513)"
# ⑮⁵（2026-10-15）：点图标先弹**探索地列表**——推 6005
# （panel_dungeon_select [12,0,0]），不再是 2005（prepare 直达备战）
assert any(x[0] == 512 and x[1] == [1, 6005] for x in cmds), "缺 trigger [1,6005]"
print("explore_qid:", c.state.get("explore_qid"))
print("q10505:", c.state["quests"].get("10505"))
assert c.state.get("explore_qid") == 10505
assert c.state["quests"]["10505"]["status"] == 3
assert c.state.get("dungeon_instance") == 12, c.state.get("dungeon_instance")
assert c.state.get("dungeon_section") == 5031, c.state.get("dungeon_section")

# 1b) 已完成的探索地再点：不发 513，但仍推列表（可反复进）
c1b = FakeConn(copy.deepcopy(real))       # 真实存档里 10505 已完成
H.h_exploration(c1b, [[32], [45005]], [], [], [[]])
cmds1b = [(u32[0][0] if u32 and u32[0] else None) for _, u32, _, _ in c1b.pushes]
print("already-done click pushes:", cmds1b)
assert 4 in cmds1b and 512 in cmds1b and 513 not in cmds1b
assert c1b.state.get("explore_qid") == 10505
assert c1b.state.get("dungeon_section") == 5031

# 1c) _select_panel_trigger 直测：105xx -> 600x 映射 + 实例号核对 + 未知 qid=0
assert Q._select_panel_trigger(10505, 12) == 6005
assert Q._select_panel_trigger(10501, 25) == 6001
assert Q._select_panel_trigger(10521, 30) == 6021
assert Q._select_panel_trigger(99999, 0) == 0
print("select trigger map OK")

# ---- 2) 最后一层摸球 -> 完成 10505 + 奖励 --------------------------------
c2 = FakeConn(copy.deepcopy(real))
c2.state.setdefault("quests", {})["10505"] = {"id": 10505, "status": 3,
                                              "pending_step": 1}
c2.state["explore_qid"] = 10505
c2.state["dungeon_section"] = 5031     # 该 section 只有 1 层（65031）
c2.state["dungeon_floor_idx"] = 1      # 越过最后一层 -> 结算
DU._on_entrance(c2)
# 2026-10-20：关底球动画结束由客户端发 S_DUNGEON cmd23，服务器即时结算
# （旧版是固定 2s 定时器，加速状态下弹得很晚）。
DU._on_entrance_done(c2)
cmds2 = [(u32[0][0] if u32 and u32[0] else None) for _, u32, _, _ in c2.pushes]
s32s = [(s32[0][0] if s32 and s32[0] else None) for _, _, s32, _ in c2.pushes]
print("complete pushes (u32):", cmds2, "| (s32):", s32s)
assert 259 in s32s, "缺副本结算 259"
# 2026-10-17：105xx 的最后一步是「ギルドに戻って報告しよう」——摸球只把
# 步骤推完，任务保持 Pending（等公会 报告 258），不再当场 Complete(514)。
assert 514 not in cmds2, "摸球不应直接 Complete(514)"
print("q10505 after:", c2.state["quests"]["10505"])
_q2 = c2.state["quests"]["10505"]
assert _q2["status"] == 3 and _q2["pending_step"] == 0 \
    and _q2["completed_step"] == 2, _q2
assert "explore_qid" not in c2.state
print("pending_exp:", c2.state.get("pending_exp"),
      "| pending_giftboxes:", c2.state.get("pending_giftboxes"))

# ---- 3) 東ボース街道（45001 -> 10501 / section 1002）：接取 + 楼层清单 -----
# 2026-10-11 二次修复：楼层 = 官方终版 50XXX 家族体系（road 美术 + 6000x 怪块）；
# 50001_00001 = 探索层（ロックラッタ/ヒツジン系）、50051_00000 = ビッグロック boss 层。
c3 = FakeConn({"quests": {}})
H.h_exploration(c3, [[32], [45001]], [], [], [[]])
cmds3 = [(u32[0][0] if u32 and u32[0] else None,
          u32[1] if u32 and len(u32) > 1 else None) for _, u32, _, _ in c3.pushes]
print("explore 45001 pushes:", [x for x in cmds3 if x[0] in (4, 512)])
assert any(x[0] == 4 for x in cmds3), "缺 [4][1]"
assert any(x[0] == 513 for x in cmds3), "缺 quest Start(513)"
assert any(x[0] == 512 and x[1] == [1, 6001] for x in cmds3), "缺 trigger [1,6001]"
assert c3.state.get("explore_qid") == 10501
assert c3.state.get("dungeon_section") == 1002
assert c3.state.get("dungeon_instance") == 25
assert DU.floors_of(c3) == ["50001_00001", "50051_00000"], DU.floors_of(c3)
print("floors_of(1002):", DU.floors_of(c3))

# ---- 4) 東ボース街道最后一层摸球 -> 完成 10501 + 奖励 ---------------------
c4 = FakeConn({"quests": {}})
c4.state.setdefault("quests", {})["10501"] = {"id": 10501, "status": 3,
                                              "pending_step": 1}
c4.state["explore_qid"] = 10501
c4.state["dungeon_section"] = 1002
c4.state["dungeon_floor_idx"] = len(DU.floors_of(c4))   # 越过最后一层 -> 结算
DU._on_entrance(c4)
DU._on_entrance_done(c4)   # 同上：cmd23 即时结算
u4 = [(u32[0][0] if u32 and u32[0] else None) for _, u32, _, _ in c4.pushes]
s4 = [(s32[0][0] if s32 and s32[0] else None) for _, _, s32, _ in c4.pushes]
print("10501 complete pushes:", u4, s4)
assert 259 in s4, "缺副本结算 259"
assert 514 not in u4, "摸球不应直接 Complete(514)"
_q4 = c4.state["quests"]["10501"]
assert _q4["status"] == 3 and _q4["pending_step"] == 0 \
    and _q4["completed_step"] == 2, _q4
assert "explore_qid" not in c4.state
print("pending_giftboxes(10501):", c4.state.get("pending_giftboxes"))

print("ALL OK")
