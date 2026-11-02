# -*- coding: utf-8 -*-
"""BOSS 层摸球 → 评价界面（259 Success）+ 列表通关标记 自测（2026-10-11 晚）。

用户报：探索地 BOSS 层摸球后没有跳出评价界面；回城后列表也没有通关评价。
根因：_on_entrance 收尾一律发 Complete(4)（客户端直回城、不弹面板）；
列表 payload 恒 clear=False。
修复：探索地（非考试）发 Success(1) + rank/ResultData（"91/92/93" 空 dict
必需——面板 new SortedDictionary(null) 会炸）；列表按 dgn_cleared 报 clear。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU
import items as IT
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


floors = None

BASE = {
    "dungeon_section": 50051,
    "dungeon_instance": 50051,
    "quests": {},
    "items": {}, "currencies": {},
}

# ---- 0) 找该 section 的最后一层 -------------------------------------------
c0 = FakeConn(copy.deepcopy(BASE))
floors = DU.floors_of(c0)
assert floors, "section 50051 应有楼层表"
print("section 50051 楼层:", floors)

BASE["dungeon_floor_idx"] = len(floors) - 1
BASE["dead_mobs"] = {floors[0]: [101, 102, 103]}
BASE["used_interacts"] = {floors[0]: ["3001", "3002"]}

# ---- 1) result_payload 结构 ------------------------------------------------
c = FakeConn(copy.deepcopy(BASE))
rank, rj, gj = DU.result_payload(c)
# ⑮⁸：rank 改为真实评价——BASE 是"清一半不到"的夹具（3/4 怪 + 2/19 箱材，
# 达成率 ~0.22）→ C。全清夹具的 S 在 §2 验。
assert rank == "C", ("半清夹具应='C'", rank)
data = json.loads(rj)
for k in ("50", "51", "91", "92", "93"):
    assert k in data, ("缺键 %s" % k, data)
assert isinstance(data["91"], dict) and isinstance(data["92"], dict) \
    and isinstance(data["93"], dict)
assert data["50"][1] == 3, ("撃破数应=3", data["50"])
print("§1 result_payload OK:", rj)

# ---- 2) 摸球收尾 -> 259 Success（非考试） ----------------------------------
# 深夜10：259 延迟 2s（球动画结束才弹报告）——等定时器落地再断言
# ⑮⁸：rank 不再是恒 S（达成率/战斗不能/Boss 回合），做一份**全清**夹具：
# 本层怪全击破 + 采掘/破坏箱全开 + Boss 回合数达标 → S。
FULL = copy.deepcopy(BASE)
_fl0 = floors[0]
_items0 = DU.FLOOR_INTERACTS.get(_fl0) or {}
FULL["dead_mobs"] = {_fl0: [u for u, it in _items0.items()
                            if int(it.get("kind") or 0) == DU.KIND_MOB]}
FULL["used_interacts"] = {_fl0: [u for u, it in _items0.items()
                                 if int(it.get("kind") or 0)
                                 in (DU.KIND_SALVAGE, DU.KIND_BREAKBOX)]}
FULL["dungeon_boss_turns"] = 3
c = FakeConn(FULL)
DU._on_entrance(c)
# 2026-10-20：不再等固定 2s——客户端球动画结束发 cmd23，服务器立刻结算。
DU._on_entrance_done(c)
r259 = [s32 for _, _, s32, _ in c.pushes if s32 and s32[0] and s32[0][0] == 259]
assert r259, "应推 259（cmd23 后立即）"
args = r259[-1][1]
assert args[2] == 1, ("gameType 应为 Success(1)", args)
strs = [s for _, _, s32, strs in c.pushes if s32 and s32[0] and s32[0][0] == 259
        for row in strs for s in row]
assert strs and strs[0] == "S", ("全清无伤+快杀应='S'", strs[:2])
body = json.loads(strs[1])
assert "91" in body and "50" in body, body
assert strs[2] == "", strs[2]
print("§2 259 Success OK：rank=S（全清夹具），战果 json 带 91/92/93 + 50")

# ---- 2b) 下午⑰ 还原核对：通关**不再**直发 みっしぃグッズ / 不再开翻牌 --------
# 用户："这个翻牌不是设计在这个副本的；咪西是关底BOSS直接掉落的"——翻牌/直发
# 已还原（goods 改由 rewards.battle_reward 的 BOSS 组掉落送出，见 _test_rewards 10b）。
V = copy.deepcopy(BASE)
V["dungeon_section"] = 3203
V["dungeon_instance"] = 108
V["dungeon_floor_idx"] = 1          # 二层链的最后一层（BOSS 层）
V["explore_qid"] = 0
c = FakeConn(V)
DU._on_entrance(c)
DU._on_entrance_done(c)
assert IT.count(c, 108) == 0 and IT.count(c, 109) == 0 and IT.count(c, 110) == 0, \
    "通关时不应直发 みっしぃグッズ（应走关底BOSS掉落）"
r259 = [s32 for _, _, s32, _ in c.pushes if s32 and s32[0] and s32[0][0] == 259]
assert r259, "应推 259"
args = r259[-1][1]
assert args[2] == 1 and args[4] == 0, ("Success + prizeType=0（无翻牌）", args)
strs = [s for _, _, s32, strs in c.pushes if s32 and s32[0] and s32[0][0] == 259
        for row in strs for s in row]
assert strs[2] == "", ("gift 应为空串（不触发抽卡）", strs[2])
print("§2b 还原 OK：通关不直发グッズ、prizeType=0、gift 空（goods 走 BOSS 掉落）")

# ---- 2c) ⑮⁵ 普通探索地（5001）通关 -> クリアボーナス翻牌（prizeType=1） -------
# 用户："这类探索地在通关评价结束后是否有翻牌"——dgn_result[5001] 有
# _giftString（裂晶片束）+ BonusCard_Wind；259 应带 prizeType=1 + giftJson
# + resultId=5001（客户端 InitLottery 翻牌），礼包真入账（耀晶片 currency）。
cc = FakeConn({"dungeon_section": 5001, "dungeon_instance": 25,
               "quests": {}, "items": {}, "currencies": {}})
cc.state["dungeon_floor_idx"] = len(DU.floors_of(cc)) - 1
DU._on_entrance(cc)
DU._on_entrance_done(cc)
r259 = [s32 for _, _, s32, _ in cc.pushes if s32 and s32[0] and s32[0][0] == 259]
assert r259, "应推 259"
args = r259[-1][1]
assert args[0] == 5001, ("resultId 应为 section._resultId=5001", args)
assert args[2] == 1, ("gameType Success", args)
assert args[4] == 1, ("prizeType 应为 1（gift 翻牌）", args)
assert args[6] == 1350, ("airshipXp 应为 _expValue=1350", args)
strs = [s for _, _, s32, strs in cc.pushes if s32 and s32[0] and s32[0][0] == 259
        for row in strs for s in row]
gj = json.loads(strs[2])
assert set(gj.keys()) == {"currency", "item", "role"}, gj
assert gj["currency"], ("礼包应有耀晶片入账", gj)
cur = {str(k): (v[0] if isinstance(v, list) else v)
       for k, v in (cc.state.get("currencies") or {}).items()}
assert sum(int(v) for v in cur.values()) > 0, ("礼包应真入账", cur)
print("§2c 探索地翻牌 OK：resultId=5001 prizeType=1 礼包=%s 余额=%s"
      % (gj["currency"], cur))

# ---- 3) 摸球收尾（考试进行中）-> 保持 Complete ------------------------------
c = FakeConn(copy.deepcopy(BASE))
c.state["quests"] = {"102": {"id": 102, "status": 3, "completed_step": 5,
                             "pending_step": 6, "pending_step_data": {}}}
# 考试：猟兵已打（q102.boss 置位避免触发剧情分支）
c.state["q102"] = {"boss": 1}
DU._on_entrance(c)
r259 = [s32 for _, _, s32, _ in c.pushes if s32 and s32[0] and s32[0][0] == 259]
assert r259 and r259[-1][1][2] == 4, ("考试应保持 Complete(4)", r259)
print("§3 考试保持 Complete OK")

# ---- 4) 列表通关标记 -------------------------------------------------------
c = FakeConn(copy.deepcopy(BASE))
c.state["dgn_cleared"] = [50051]
DU.push_instance_list(c, 50051)
lst = [s for _, _, s32, strs in c.pushes if s32 and s32[0] and s32[0][0] == 262
       for row in strs for s in row]
arr = json.loads(lst[-1])
assert arr[0]["9"] is True, ("已通关应 clear=True", arr)
assert arr[0]["11"] == "S", ("已通关 Score 应为 'S'（评价文字+扫讨门槛）", arr)
c2 = FakeConn(copy.deepcopy(BASE))
DU.push_instance_list(c2, 50052)
lst2 = [s for _, _, s32, strs in c2.pushes if s32 and s32[0] and s32[0][0] == 262
        for row in strs for s in row]
arr2 = json.loads(lst2[-1])
assert arr2[0]["9"] is False, ("未通关应 clear=False", arr2)
assert arr2[0]["11"] == "", ("未通关 Score 应为空", arr2)
# many 版（探索地/事件副本列表）
many = json.loads(DU.instance_list_payload_many([5001, 5002], [5001]))
assert many[0]["11"] == "S" and many[1]["11"] == "", many
assert many[0]["9"] is True and many[1]["9"] is False, many
print("§4 列表 clear/Score 标记 OK：50051=True/'S'、50052=False/''、many 同")

print()
print("ALL OK")
