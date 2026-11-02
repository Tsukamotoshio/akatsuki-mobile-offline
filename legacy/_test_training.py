"""一次性功能测试：快速战斗「战斗训练」（QuickBattle / training_event）。

① Sync(1) 必须回 17（不然面板转圈）；② Execute(2) 回 18 并推该关战斗；
③ 战斗胜利钩子补推 check（30059 完成 quest 41012 + 礼物盒）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpc_ids as R
import training as T
import quests as Q


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


Q.persist = lambda conn: None     # 不碰真实存档

# ---- ① Sync ---------------------------------------------------------------
assert T.stage(1012)["_quest"] == 41012 and T.stage(1012)["_trigger"] == 70010
c = FakeConn()
T.handle(c, [[1], []], [[77]], [], [])
mod, u32, u64, s32, strs = c.pushes[-1]
assert mod == R.C_TRAINING_EVENT
assert u32 == [[17], [0]], u32
assert u64 == [[77]], u64
assert "entrance" in strs[0][0] and "purchase" in strs[0][0], strs
print("sync OK:", strs[0][0])

# ---- ② Execute -> 回 18 + 推战斗（并先推 513 Start 让客户端"认识"任务）------
calls = {}
import battle as B
B.start_trigger_battle = (lambda conn, mg, scene, trigger_id=0, count=None:
                          calls.update(mg=mg, scene=scene, tid=trigger_id))
T.handle(c, [[2], [1012, 30056]], [[88]], [], [])
assert c.pushes[-1][1] == [[18], [0, 1012]], c.pushes[-1]
assert calls == {"mg": 5010, "scene": 205, "tid": 70010}, calls
assert c.state["quickbattle"] == {"te": 1012, "quest": 41012, "trigger": 70010}
assert c.state["qb_entrance"]["1012"] == 1
assert any(p[0] == R.C_QUEST and p[1] == [[513], [41012]] for p in c.pushes), \
    "缺 513 Start（不回的话客户端不认识任务，514 会被丢）"
print("execute OK:", calls)

# 教程说明关（type 0，关卡 1001 -> quest 41001）-> 回 18 + 推教学剧情触发器 30005
# （30005 = 完成 41001 + AVG 14001 —— 客户端的"前期剧情对话"就是这个 AVG）
c2 = FakeConn()
T.handle(c2, [[2], [1001, 30003]], [[89]], [], [])
assert any(p[1] == [[18], [0, 1001]] for p in c2.pushes), c2.pushes
assert c2.state["quests"]["41001"]["status"] == 4
assert any(p[0] == R.C_TRIGGER and p[1] == [[512], [1, 30005]] for p in c2.pushes), \
    "缺教学 AVG 触发器 30005 推送"
assert "quickbattle" not in c2.state
print("tutorial stage OK (30005 pushed)")

# 已完成后重进 -> 推"重看"触发器（30004 = C1-完成 + AVG 14001）
c2b = FakeConn({"quests": {"41001": {"id": 41001, "status": 4,
                                     "completed_step": 1, "pending_step": 0}}})
T.handle(c2b, [[2], [1001, 30003]], [[90]], [], [])
assert any(p[0] == R.C_TRIGGER and p[1] == [[512], [1, 30004]] for p in c2b.pushes), c2b.pushes
print("tutorial replay OK (30004 pushed)")

# ---- ③ 战斗胜利钩子 -> 完成 quest 41012 ------------------------------------
# ⚠️ 深夜10 起结算**挂起**（qb_pending）：回城/重开训练面板时 _flush_pending 落地
fired = T.after_battle(c, 70010)
assert fired == [(41012, 30059)], fired
assert c.state.get("qb_pending"), "战斗结束时应挂起结算"
assert c.state["quests"].get("41012", {}).get("status") != 4, "挂起时不应已完成"
assert "quickbattle" not in c.state
# 回城：训练面板重开（任意 cmd 触发 flush）→ 结算落地
T.handle(c, [[1], []], [[7]], [], [])
assert not c.state.get("qb_pending"), "Sync 时应已结算"
assert c.state["quests"]["41012"]["status"] == 4
assert any(p[0] == R.C_QUEST and p[1] == [[514], [41012]] for p in c.pushes), "缺 514 Complete"
assert any(p[0] == R.C_TRIGGER and p[1] == [[512], [1, 30059]] for p in c.pushes), "缺 30059 推送"
# 深夜10 起礼盒**即时发放**（granted_giftbox_triggers 记幂等键 "tid:gid"）
assert any(s.endswith(":1041012") for s in
           (c.state.get("granted_giftbox_triggers") or [])), \
    ("缺礼盒 1041012 的发放记录", c.state.get("granted_giftbox_triggers"))
assert T.after_battle(c, 70010) == []          # 已消费，不重复
# 别的战斗 trigger 不会误触发
c3 = FakeConn({"quickbattle": {"te": 1012, "quest": 41012, "trigger": 70010}})
assert T.after_battle(c3, 60102) == []
print("after_battle OK")

# ---- ④ 星级成就（_stageAchv -> achv 授予 / init / poll）--------------------
import json as _json
import achv
stars = c.state.get("achievements") or {}
# 三星节点必须都在；另有等级成就（3001 系）等其它条目是后来的钩子加的，不管
assert {"100020", "100050", "100080"} <= set(stars.keys()), stars
js = _json.loads(achv.init_json(c))
assert js["flag"] & 2 and len(js["achieved"]) >= 3, js
# poll 取走结果 -> 34 + Gained 列表
c.pushes = []
achv.handle(c, [[18], []], [[301]], [], [])
mod, u32, u64, s32, strs = c.pushes[-1]
assert u32 == [[34], [0]], u32
gained = _json.loads(strs[0][0])
assert gained[0]["type"] == 1 and gained[0]["data"]["id"] == 100020, gained
# 再 poll -> 35 Empty（队列已空）
achv.handle(c, [[18], []], [[302]], [], [])
assert c.pushes[-1][1] == [[35], [0]], c.pushes[-1]
# 领奖：回 36 + 裸整数 id
# （2026-10-30 安全审计：领奖必须已达成；测试先授予 100001）
achv.grant(c, [100001], silent=True)
achv.handle(c, [[19], [100001]], [[303]], [], [])
assert c.pushes[-1][1] == [[36], [0]] and c.pushes[-1][4] == [["100001"]]
assert 100001 in c.state["achv_rewarded"]
print("achv OK")

# ---- ⑤ 训练战斗回城判定（battle._training_battle）---------------------------
# 训练战斗（trigger 70010 等）打完**不推** SwitchCity（客户端自返回街区、
# 面板自动重开）；剧情战斗（60102 等）仍走服务器回城推送。
import battle as B
assert T.is_training_trigger(70010), "70010 应识别为训练战斗"
assert not T.is_training_trigger(60102), "60102 是剧情战斗，不该识别成训练"
assert not T.is_training_trigger(0)
c5 = FakeConn({"battle_mobs": {"trigger_id": 70010}})
assert B._training_battle(c5) is True
c5b = FakeConn({"battle_mobs": {"trigger_id": 60102}})
assert B._training_battle(c5b) is False
c5c = FakeConn()
assert B._training_battle(c5c) is False
print("training-return OK（70010 不推回城 / 60102 走剧情回城）")

# ---- ⑥ AP 消耗：Execute 扣该关 _ap（EnergyType.Action=1）并推 513 Update ----
import energy as E
import handlers as H
c6 = FakeConn()
H.h_energy(c6, [[256], []], [], [], [])               # 登录 Sync：初始 100
assert '"energy":100' in c6.pushes[-1][4][0][0], c6.pushes[-1][4][0][0]
T.handle(c6, [[2], [1012, 30056]], [[101]], [], [])   # 1012 的 _ap=6
upd = [p for p in c6.pushes if p[0] == R.C_ENERGY and p[1][0][0] == 513]
assert upd, "Execute 应推 513 Update 扣 AP"
import json as _j2
d = _j2.loads(upd[-1][4][0][0])
assert d["type"] == 1 and d["energy"] == 94, d        # 100 - 6
assert c6.state["energies"]["1"] == 94
c6.pushes = []
H.h_energy(c6, [[256], []], [], [], [])               # 再 Sync 是扣后的值
assert '"energy":94' in c6.pushes[-1][4][0][0], c6.pushes[-1][4][0][0]
print("energy OK（1012 扣 6 点：100 -> 94）")

# ---- ⑦ 关卡奖励：_rushGift 礼盒（2026-10-18 用户实报 2章25场） --------
# 1225 的战斗说明（75029）=「ドロップ：遊撃士・剣の推薦状、フレンド支援
# チケット、セプチウム」；_rushGift=1141225 里直接槽 = _rewardType 的超集：
#   1400 米拉 + 1117×6 + 1077 遊撃士・剣の推薦状×3 + 池79（セプチウム×1~2）
import currency as C
import items as IT
row1225 = T.stage(1225)
assert row1225.get("_rushGift") == 1141225, row1225
assert int(row1225.get("_rewardText") or 0) == 75029, row1225
c7 = FakeConn()
T._grant_stage_rewards(c7, row1225)
assert IT.count(c7, 1117) >= 6, IT.count(c7, 1117)
assert IT.count(c7, 1077) >= 3, ("缺 1077 遊撃士・剣の推薦状", IT.count(c7, 1077))
assert C.get(c7, 16) >= 1400, C.get(c7, 16)
assert IT.count(c7, 131) >= 1, ("缺セプチウム（池79）", IT.count(c7, 131))
print("stage-reward OK：1225 -> 米拉1400 / 1117×6 / 1077×3 / セプチウム")

# 无 _rushGift 的关卡退回旧数组（例：2101）——这里只验证不会崩、旧槽照发
row2101 = T.stage(2101)
c7b = FakeConn()
T._grant_stage_rewards(c7b, row2101)
assert C.get(c7b, 16) >= 1000 and IT.count(c7b, 1116) >= 5, \
    (C.get(c7b, 16), IT.count(c7b, 1116))
print("stage-reward fallback OK：2101 旧数组路径")

# ---- ⑧ 已通关关卡的"说明掉落"一次性补发 --------------------------------
# 只补差额：1077（giftbox 有、_rewardType 没有）；有说明文的关卡补 1 次池。
c8 = FakeConn({"quests": {"41225": {"id": 41225, "status": 4,
                                    "completed_step": 1, "pending_step": 0}}})
n8 = T.backfill_stage_drops(c8)
assert n8 == 1, n8
assert IT.count(c8, 1077) >= 3, IT.count(c8, 1077)
assert IT.count(c8, 131) >= 1, IT.count(c8, 131)
assert 1225 in (c8.state.get("train_drop_backfill_v1") or []), c8.state
before = (IT.count(c8, 1077), IT.count(c8, 131))
assert T.backfill_stage_drops(c8) == 0, "重复登录不该再补"
assert (IT.count(c8, 1077), IT.count(c8, 131)) == before, "补发应幂等"
print("backfill OK：1225 补 1077×3 + セプチウム，幂等")

print("ALL OK")
