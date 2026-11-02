# -*- coding: utf-8 -*-
"""2026-10-11 晚三批次（Round C）自测：

A) 石英实时覆盖：272/273 记账（含 0 标记）→ role_def.quartz 覆盖（属性/显示）
   + 插拔后自动重推角色数据（role sync）。
B) 撤退：S_RETREAT(7) → 259 Retreat(3)（惩罚面板）+ result "60" 空表 +
   报实际所在 section（InitPenalty 直接读 row.WithdrawRate，行缺失= NRE）。
C) 抽卡扣费：method 20 = BC 250/2250；不足 → errno 3 不抽；-2 → 扣抽卡券 121。
D) 推薦状归 Soul 袋：class 9 → 类型 9（指名召集 GetItemCount 读它）+ 老档迁移。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import currency as CUR
import dungeon as DU
import handlers as H
import items as IT
import player_data as PD
import quests as Q
import rpc_ids as R

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.uint64s = []       # (uint32, uint64) 旁路（pushes 四元组放不下）

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))
        if uint64 is not None:
            self.uint64s.append((uint32, uint64))


print("============ A) 石英实时覆盖（role_def） ============")
c = FakeConn({
    "items": {"91001": {"a": 1, "slot": 21, "bp": 8},      # フォース（大师）
              "308001": {"a": 1, "slot": 25, "bp": 8}},    # 妨害（普通）
    "item_slot_next": 30, "roles_owned": [62105],
})
# 插入前：quartz 是设计默认值
d0 = PD.role_def(62105, c)
# 272 插 slot0（フォース）+ slot3（妨害）
c.pushes.clear()
H.h_orbment(c, [[272], [0, 1, 21]], [], [], [["role-local-62105"]])
H.h_orbment(c, [[272], [3, 1, 25]], [], [], [["role-local-62105"]])
d = PD.role_def(62105, c)
assert d["quartz"][0] == 91001 and d["quartz"][3] == 308001, d["quartz"]
assert len(d["quartz"]) == 7, d["quartz"]
print("A1 OK：role_def.quartz =", d["quartz"][:4], "...（插的两颗都在）")

# 插拔后应自动重推该角色（SyncRole 561 —— 只有它派发 PlayerRole 事件 2，
# 导力器面板的实时刷新挂在该事件上；513/SyncData 只派发事件 1，面板不刷新）
syncs = [(u32, strs) for m, u32, _, strs in c.pushes
         if m == R.C_ROLE and u32 and u32[0] and u32[0][0] == 561]
assert syncs, ("272 后应推 SyncRole(561)",
               [(m, u32) for m, u32, _, _ in c.pushes])
pay = json.loads(syncs[-1][1][0][0])
q = pay["roles_data"]["62105"]["quartz"]
assert q[0] == 91001 and q[3] == 308001, ("561 载荷应带覆盖后的 quartz", q)
print("A2 OK：272 后推 SyncRole(561)（事件 2）→ 面板立即刷新；"
      "载荷 quartz =", q[:4], "...")

# 273 拔 slot0 → 0 标记（不会退回设计默认主石英）
H.h_orbment(c, [[273], [0]], [], [], [["role-local-62105"]])
d = PD.role_def(62105, c)
assert d["quartz"][0] == 0, ("拔除后应覆盖为 0（不是设计默认值）", d["quartz"])
syncs2 = [(u32, strs) for m, u32, _, strs in c.pushes
          if m == R.C_ROLE and u32 and u32[0] and u32[0][0] == 561]
pay2 = json.loads(syncs2[-1][1][0][0])
assert pay2["roles_data"]["62105"]["quartz"][0] == 0, \
    ("解除后 561 载荷 quartz[0] 应为 0（面板据此清槽）",
     pay2["roles_data"]["62105"]["quartz"])
H.h_orbment(c, [[273], [3]], [], [], [["role-local-62105"]])
d = PD.role_def(62105, c)
assert d["quartz"][3] == 0, d["quartz"]
print("A3 OK：273 拔除 → quartz 覆盖 0 + 推 561（解除后面板立即清槽）")

# 同步载荷过滤 0 标记（防客户端 InsertQuartz(null)）
payload = json.loads(H._orbment_payload(c))
ob = payload["orbments"]["role-local-62105"]
assert ob["master_quartz_sid"] == 0, ob
assert all(int(v) for v in ob["slot_quartz_iids"].values()), ob
assert "3" not in ob["slot_quartz_iids"] or ob["slot_quartz_iids"]["3"], ob
print("A4 OK：512 载荷过滤 0 标记（master_sid=0 / 无空槽项）")

# 未动过的角色保持设计默认，且槽号不错位（③⁸⁰）：
#   201 ナハト：主石英=0（设计无默认核心回路），302001(HP1) 是**槽1**默认
d201 = PD.role_def(201, c)
assert d201["quartz"][0] == 0, d201["quartz"]
assert d201["quartz"][1] == 302001, d201["quartz"]
#   62105 リィシャ（orbment 1166）：槽3 默认 308701（電光石火1）
c_clean = FakeConn({})
d62105 = PD.role_def(62105, c_clean)
assert d62105["quartz"][0] == 0 and d62105["quartz"][3] == 308701, \
    d62105["quartz"]
print("A5 OK：设计默认槽位 1 基不错位（201 q0=0/q1=302001；62105 q3=308701）")

print()
print("============ B) 撤退 259 Retreat(3) ============")
c2 = FakeConn({
    "dungeon_section": 50051, "dungeon_instance": 50051,
    "dungeon_floor_idx": 0, "quests": {},
    "items": {}, "currencies": {},
    "dead_mobs": {}, "used_interacts": {},
})
DU.handler(c2, [[7], []], [[]])
r259 = [s32 for _, _, s32, _ in c2.pushes if s32 and s32[0] and s32[0][0] == 259]
assert r259, "S_RETREAT 应回 259"
args = r259[-1][1]
assert args[1] == 50051, ("sectionId 应为实际所在 section", args)
assert args[2] == 3, ("gameType 应为 Retreat(3)", args)
strs = [s for _, _, s32, strs in c2.pushes
        if s32 and s32[0] and s32[0][0] == 259 for row in strs for s in row]
body = json.loads(strs[1])
# 2026-10-13 晚⑤：撤退评价从 "S" 改 "D"（用户："撤退评价也是S"）。
# UICompleteRating 只认 S/A/B/C/D；撤退=未通关 → D。
assert strs[0] == "D" and "60" in body and body["60"] == [], (strs[0], body)
assert "50" in body and "91" in body, body
print("B OK：撤退 -> 259 [sec=%s, Retreat(3)]，rank=D，json 带 60/50/91"
      % args[1])

print()
print("============ C) 抽卡扣费 ============")

# C1 box 13697（method 20，BC，非限定）：十连 -2250 / 单抽 -250
# 2026-10-30：box 1 改成教学免费，价格测试改用同 method 的 13697。
c3 = FakeConn({"currencies": {"1": [1000000, 0]}, "items": {},
               "item_slot_next": 1, "roles_owned": []})
H.h_gacha(c3, [[1], [13697, 2, 1]], [], [], [[]])
assert CUR.get(c3, 1) == 1000000 - 2250, CUR.get(c3, 1)
H.h_gacha(c3, [[1], [13697, 1, 1]], [], [], [[]])
assert CUR.get(c3, 1) == 1000000 - 2250 - 250, CUR.get(c3, 1)
print("C1 OK：box13697/method20 十连 -2250、单抽 -250（BC 余额 %s）" % CUR.get(c3, 1))

# C1b 教学 box 1：0 BC 也能抽，不扣费
c3b = FakeConn({"currencies": {"1": [0, 0]}, "items": {},
                "item_slot_next": 1, "roles_owned": [],
                "gacha_draws": {}})
H.h_gacha(c3b, [[1], [1, 1, 1]], [], [], [[]])
assert CUR.get(c3b, 1) == 0, CUR.get(c3b, 1)
print("C1b OK：教学 box1 免费，0 BC 也能单抽")

# C2 余额不足 → errno 3，不扣不抽
c4 = FakeConn({"currencies": {"1": [100, 0]}, "items": {},
               "item_slot_next": 1, "roles_owned": []})
H.h_gacha(c4, [[1], [13697, 2, 1]], [], [], [[]])
r2 = [u32 for _, u32, _, _ in c4.pushes
      if u32 and u32[0] and u32[0][0] == 2]
assert r2 and r2[-1][1][1] == 3, ("应回 errno=3 NotEnoughMoney", r2)
assert CUR.get(c4, 1) == 100, CUR.get(c4, 1)
print("C2 OK：余额不足 -> errno 3，余额不变（100）")

# C3 box 20（method 11，-2 抽卡券；常设非限定）：十连扣 121 x10
c5 = FakeConn({"currencies": {}, "items": {"121": {"a": 12, "slot": 2, "bp": 2}},
               "item_slot_next": 5, "roles_owned": []})
H.h_gacha(c5, [[1], [20, 2, 1]], [], [], [[]])
assert IT.count(c5, 121) == 2, IT.count(c5, 121)
# 券不足 10 → 拒绝
H.h_gacha(c5, [[1], [20, 2, 1]], [], [], [[]])
assert IT.count(c5, 121) == 2, IT.count(c5, 121)
r2b = [u32 for _, u32, _, _ in c5.pushes
       if u32 and u32[0] and u32[0][0] == 2]
assert r2b[-1][1][1] == 3, r2b[-1]
print("C3 OK：box11/method11 十连扣券 121 x10（剩 2）；不足被拒(errno 3)")

print()
print("============ D) 推薦状 -> Soul 袋（类型 9） ============")
assert IT.bag_for_item(1014) == 9, ("推薦状应归 Soul(9)", IT.bag_for_item(1014))
assert IT.bag_for_item(308001) == 8, IT.bag_for_item(308001)   # 石英不受影响
c6 = FakeConn({"items": {"1014": {"a": 34, "slot": 9, "bp": 2},
                         "131": {"a": 5, "slot": 4, "bp": 2}},
               "item_slot_next": 40})
n = IT.migrate_bags(c6)
# 1014：bp2→9（+1）；131：素材 bp2→5 搬倉庫（+1）→ 共 2
assert n == 2 and c6.state["items"]["1014"]["bp"] == 9, (n, c6.state["items"])
data = json.loads(IT.sync_json(c6))
bt = data["backpack_type"]
assert "9" in bt and "9" in bt["9"]["sid"], ("类型 9 应有推薦状", bt.get("9"))
assert "9" not in bt.get("2", {}).get("sid", {}), "推薦状不应再出现在随身包"
assert "4" in bt["5"]["sid"], "素材进倉庫·素材页(5)（深夜10）"
print("D OK：1014 迁移 bp2->9（Soul 页）；131 搬倉庫·素材页")

print()
print("============ E) 石英强化（274 -> 531） ============")
import handlers as H2

# 费用表（从导出读，避免写死）：18001(妨害) cost 160401
QUP = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "quartz_upgrade.json"), encoding="utf-8"))
Q18001 = QUP["quartz"]["18001"]
C160401 = QUP["_costs"][str(Q18001["cost"])]

# E1 装备中的妨害 308001 -> 308002（费用 = cost 160401：时耀晶片 x75）
c7 = FakeConn({
    "items": {"308001": {"a": 1, "slot": 25, "bp": 8}},
    "item_slot_next": 40,
    "orbments": {"role-local-62105": {
        "master_iid": 0, "slots": {"3": 25}, "iids": {"3": 308001}}},
    "roles_owned": [62105],
    "currencies": {"36": [200, 0]},
})
try:
    cost_amt = C160401["curr"][0][1]
    cost_type = C160401["curr"][0][0]
except Exception:
    cost_amt, cost_type = 75, 36
H2.h_orbment(c7, [[274], [3, 1, 25]], [], [], [["role-local-62105"]])
p531 = [u32 for _, u32, _, _ in c7.pushes
        if u32 and u32[0] and u32[0][0] == 531]
# ③⁷⁸（2026-10-17）：531 的 bpt 归一化为 BackpackType.Quartz(5)——客户端
# 531 处理用它反查：只有 Quartz(8) 分支才把新石英塞回本地 Orbment（原样回显
# 客户端的 1/2/3 会让已装备槽强化后显示空）。见 handlers.h_orbment 274 段。
assert p531 and p531[-1][1] == [3, 5, 25], ("应回 531 [3,5,25]", p531)
assert "308001" not in c7.state["items"], c7.state["items"]
rec = c7.state["items"].get("308002")
assert rec and rec["slot"] == 25 and rec["bp"] == 8, \
    ("新石英应沿用原槽 25 / bp 8", rec)
assert c7.state["orbments"]["role-local-62105"]["iids"]["3"] == 308002
assert CUR.get(c7, cost_type) == 200 - cost_amt, (CUR.get(c7, cost_type),)
sym = [(u32, strs) for m, u32, _, strs in c7.pushes
       if m == R.C_ROLE and u32 and u32[0] and u32[0][0] == 561]
assert sym and json.loads(sym[-1][1][0][0])["roles_data"]["62105"][
    "quartz"][3] == 308002, "561 载荷应带新石英"
print("E1 OK：装备中妨害 308001->308002（槽不变/扣 %s x%s/531+561）"
      % (cost_type, cost_amt))

# E2 背包里（未装备）的石英强化：uid 空、531 [0, bp, 槽]，双类型镜像跟随
c8 = FakeConn({
    "items": {"308002": {"a": 1, "slot": 30, "bp": 8}},
    "item_slot_next": 41,
    "currencies": {"36": [500, 0]},
})
C160402 = QUP["_costs"][str(QUP["quartz"]["18002"]["cost"])]
amt2 = C160402["curr"][0][1]
H2.h_orbment(c8, [[274], [0, 1, 30]], [], [], [[]])
p531b = [u32 for _, u32, _, _ in c8.pushes
         if u32 and u32[0] and u32[0][0] == 531]
assert p531b and p531b[-1][1] == [0, 5, 30], p531b    # ③⁷⁸：bpt 归一化 5
rec2 = c8.state["items"].get("308003")
assert rec2 and rec2["slot"] == 30, rec2
p145 = [json.loads(s) for _, _, _, strs in c8.pushes if strs
        for row in strs for s in row
        if isinstance(s, str) and 'backpack_type' in s]
pay = p145[-1]["backpack_type"]
assert pay.get("8", {}).get("sid", {}).get("30", {}).get("iid") == 308003, pay
assert pay.get("3", {}).get("sid", {}).get("30", {}).get("iid") == 308003, \
    ("未装备石英应带所在处镜像（缺 loc 默认倉庫=3）", pay)
print("E2 OK：背包石英 308002->308003（531 [0,1,30] + 双类型镜像）")

# E3 费用不足 -> Error(65535,3)，不扣不换
c9 = FakeConn({
    "items": {"308001": {"a": 1, "slot": 25, "bp": 8}},
    "item_slot_next": 40,
    "orbments": {"role-local-62105": {"iids": {"3": 308001}, "slots": {"3": 25}}},
    "roles_owned": [62105],
    "currencies": {"36": [10, 0]},
})
H2.h_orbment(c9, [[274], [3, 1, 25]], [], [], [["role-local-62105"]])
perr = [u32 for _, u32, _, _ in c9.pushes
        if u32 and u32[0] and u32[0][0] == 65535]
assert perr and perr[-1][1] == [3], ("应回 Error(65535,3)", perr)
assert "308001" in c9.state["items"] and CUR.get(c9, 36) == 10
print("E3 OK：费用不足 -> Error(65535,3)，物品/货币不动")

# E4 大师石英（フォース 91001，XP 250 未满）-> 拒绝（客户端也会置灰按钮）
c10 = FakeConn({
    "items": {"91001": {"a": 1, "slot": 20, "bp": 8}},
    "item_slot_next": 40,
    "orbments": {"role-local-62105": {"master_iid": 91001,
                                      "slots": {}, "iids": {}}},
    "roles_owned": [62105],
    "currencies": {"16": [999999, 0], "34": [9999, 0]},
})
H2.h_orbment(c10, [[274], [0, 1, 20]], [], [], [["role-local-62105"]])
perr2 = [u32 for _, u32, _, _ in c10.pushes
         if u32 and u32[0] and u32[0][0] == 65535]
assert perr2 and perr2[-1][1] == [3], perr2
assert "91001" in c10.state["items"], "大师石英不应被换掉"
print("E4 OK：大师石英未满 XP -> 拒绝（Error 3）")

# E5 战斗大师石英 XP：装备中的フォース +30/胜（attr.xp + 145 + 530）
c11 = FakeConn({
    "items": {"91001": {"a": 1, "slot": 20, "bp": 8}},
    "item_slot_next": 40, "deploy": [62105], "roles_owned": [62105],
    "orbments": {"role-local-62105": {"master_iid": 91001,
                                      "slots": {}, "iids": {}}},
})
mq = H2.award_battle_master_xp(c11, gain=30)
assert mq.get("role-local-62105") == (0, 30), mq
assert IT.get_attr_xp(c11, 91001) == 30, IT.get_attr_xp(c11, 91001)
p530 = [u32 for _, u32, _, _ in c11.pushes
        if u32 and u32[0] and u32[0][0] == 530]
assert p530 and p530[-1][1] == [30], ("应推 530 [30]", p530)
p145x = [s for _, _, _, strs in c11.pushes if strs
         for row in strs for s in row
         if isinstance(s, str) and '"xp"' in s]
assert p145x, "145 应带 attr.xp"
print("E5 OK：战斗 +30 大师石英 XP（attr.xp=30，145 带 attr，530 已推）")

# E6 满 XP 后强化放行：フォース 91001 -> 91002（扣 cost 170109）
c12 = FakeConn({
    "items": {"91001": {"a": 1, "slot": 20, "bp": 8,
                        "attr": {"xp": 250}},
              "75601": {"a": 50, "slot": 30, "bp": 2}},
    "item_slot_next": 40, "roles_owned": [62105],
    "orbments": {"role-local-62105": {"master_iid": 91001,
                                      "slots": {}, "iids": {}}},
    "currencies": {"16": [999999, 0], "34": [9999, 0]},
})
H2.h_orbment(c12, [[274], [0, 1, 20]], [], [], [["role-local-62105"]])
p531c = [u32 for _, u32, _, _ in c12.pushes
         if u32 and u32[0] and u32[0][0] == 531]
assert p531c and p531c[-1][1] == [0, 5, 20], ("应回 531", p531c)  # ③⁷⁸ bpt→5
assert "91001" not in c12.state["items"] and "91002" in c12.state["items"], \
    c12.state["items"].keys()
assert c12.state["items"]["91002"].get("attr") in ({}, None), \
    ("新石英 XP 应清零", c12.state["items"]["91002"])
assert c12.state["orbments"]["role-local-62105"]["master_iid"] == 91002
assert IT.count(c12, 75601) == 40, IT.count(c12, 75601)   # cost 还要 10 个
sym2 = [(u32, strs) for m, u32, _, strs in c12.pushes
        if m == R.C_ROLE and u32 and u32[0] and u32[0][0] == 561]
assert sym2 and json.loads(sym2[-1][1][0][0])["roles_data"]["62105"][
    "quartz"][0] == 91002, "561 应带新主石英"
print("E6 OK：满 XP 放行强化 フォース->91002（成本扣费/XP 清零/561+531）")

# E7 GM qxpmax：拉满所有大师石英 XP
c13 = FakeConn({
    "items": {"91001": {"a": 1, "slot": 20, "bp": 8},
              "91002": {"a": 1, "slot": 21, "bp": 8, "attr": {"xp": 20}}},
    "item_slot_next": 40, "roles_owned": [62105],
    "orbments": {"role-local-62105": {"master_iid": 91002,
                                      "slots": {}, "iids": {}}},
})
n_chg, n_push = H2.gm_max_master_quartz_xp(c13)
assert n_chg == 2, (n_chg, n_push)
cap1 = H2._quartz_upgrade_info(91001)["xp_cap"]
cap2 = H2._quartz_upgrade_info(91002)["xp_cap"]
assert IT.get_attr_xp(c13, 91001) == cap1, (IT.get_attr_xp(c13, 91001), cap1)
assert IT.get_attr_xp(c13, 91002) == cap2, (IT.get_attr_xp(c13, 91002), cap2)
p530d = [u32 for _, u32, _, _ in c13.pushes
         if u32 and u32[0] and u32[0][0] == 530]
assert p530d and p530d[-1][1] == [cap2], (p530d, cap2)
print("E7 OK：qxpmax 拉满（改 2 件，530 [%s]，cap %s/%s）"
      % (cap2, cap1, cap2))

print()
print("============ F) 替换插入：旧石英回背包（实机报换下的回路消失） ============")


def _mirror_pushes(conn):
    """收集 145 里的 backpack_type 映射（{类型: {"sid": {槽: item}}}）。"""
    out = []
    for _, _, _, strs in conn.pushes:
        for row in strs or []:
            for s in row:
                if isinstance(s, str) and 'backpack_type' in s:
                    out.append(json.loads(s).get("backpack_type") or {})
    return out


# F1 主石英替换：91001 装备中，背包的 91003 插槽 0 → 91001 应回背包展示
c14 = FakeConn({
    "items": {"91001": {"a": 1, "slot": 20, "bp": 8, "attr": {"xp": 250}},
              "91003": {"a": 1, "slot": 30, "bp": 8}},
    "item_slot_next": 40, "roles_owned": [62105],
    "orbments": {"role-local-62105": {"master_iid": 91001, "master_sid": 20,
                                      "slots": {}, "iids": {}}},
})
H2.h_orbment(c14, [[272], [0, 1, 30]], [], [], [["role-local-62105"]])
m14 = c14.state["orbments"]["role-local-62105"]
assert m14["master_iid"] == 91003 and m14["master_sid"] == 30, m14
ps = _mirror_pushes(c14)
add_old = any(p.get("3", {}).get("sid", {}).get("20", {}).get("iid") == 91001
              for p in ps)
rm_new = any(p.get("3", {}).get("sid", {}).get("30", {}).get("iid") == 0
             for p in ps)
assert add_old and rm_new, ("旧石英应加回所在处镜像(3)、新石英撤镜像",
                            add_old, rm_new)
bt = json.loads(IT.sync_json(c14))["backpack_type"]
assert bt["3"]["sid"]["20"]["iid"] == 91001 and "20" in bt["8"]["sid"], bt
print("F1 OK：主石英替换 91001→91003，旧石英回背包（145 加回 + sync 双类型）")

# F2 普通槽替换：妨害 308001 在槽3，背包的 防御1 300001 插槽3 → 308001 回背包
c15 = FakeConn({
    "items": {"308001": {"a": 1, "slot": 25, "bp": 8},
              "300001": {"a": 1, "slot": 28, "bp": 8}},
    "item_slot_next": 40, "roles_owned": [62105],
    "orbments": {"role-local-62105": {"master_iid": 0,
                                      "slots": {"3": 25},
                                      "iids": {"3": 308001}}},
})
H2.h_orbment(c15, [[272], [3, 1, 28]], [], [], [["role-local-62105"]])
m15 = c15.state["orbments"]["role-local-62105"]
assert m15["iids"]["3"] == 300001, m15
ps2 = _mirror_pushes(c15)
assert any(p.get("3", {}).get("sid", {}).get("25", {}).get("iid") == 308001
           for p in ps2), ps2
print("F2 OK：普通槽替换 妨害→防御1，旧石英 308001 回背包")

# F3 同 id 重插（旧==新）：不应动镜像
c16 = FakeConn({
    "items": {"308001": {"a": 1, "slot": 25, "bp": 8}},
    "item_slot_next": 40, "roles_owned": [62105],
    "orbments": {"role-local-62105": {"master_iid": 0,
                                      "slots": {"3": 25},
                                      "iids": {"3": 308001}}},
})
H2.h_orbment(c16, [[272], [3, 1, 25]], [], [], [["role-local-62105"]])
ps3 = _mirror_pushes(c16)
assert not any(p.get("3", {}).get("sid", {}).get("25", {}).get("iid") == 308001
               for p in ps3), ("同 id 重插不应把镜像加回", ps3)
print("F3 OK：同 id 重插不动镜像（仍视为装备中）")

print()
print("============ G) 指名召集 S_ROLE_SHOP 272 → 528 ============")

# 数据源：servers/role_shop.json（build_role_shop.py 导出，110 行）
_RS = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "role_shop.json"), encoding="utf-8"))

row66 = next(r for r in _RS["rows"] if r["role"] == 66)
assert row66["item"] == 1115 and row66["need"] == 20 and row66["notify"] == 2, row66

# ---- G1 用户实况：シルバーみっしぃ★3 推薦状恰好 20 ----
c17 = FakeConn({
    "items": {"1115": {"a": 20, "slot": 11, "bp": 9}},
    "item_slot_next": 20, "roles_owned": [], "levels": {},
})
H.h_role_shop(c17, [[272], [66, 2, 1]], [], [], [])
rs = [u32 for m, u32, _, _ in c17.pushes if m == R.C_ROLE_SHOP]
assert rs and rs[-1][0][0] == 528 and rs[-1][1][0] == 66, ("应回 528 [66]", rs)
assert IT.count(c17, 1115) == 0, "应扣光 20 个推薦状"
assert 66 in c17.state["roles_owned"], "角色 66 应入账"
# 顺序：513（角色表先有角色）先于 528（客户端弹获得通知，同抽卡防 NRE）
seq = [(m, u32[0][0]) for m, u32, _, _ in c17.pushes
       if m in (R.C_ROLE, R.C_ROLE_SHOP) and u32 and u32[0]]
i528 = seq.index((R.C_ROLE_SHOP, 528))
assert (R.C_ROLE, 513) in seq and seq.index((R.C_ROLE, 513)) < i528, seq
print("G1 OK：要請 role=66 ×1 → 扣 1115×20 → 角色入账 → 先 513 后 528")

# 扣光后背包 145 必须是 iid=0 删除信号（不是"原 id + 0"残留）
cells = []
for m, u32, _, strs in c17.pushes:
    if m == R.C_BACKPACK and u32 and u32[0] and u32[0][0] == 145:
        for s in strs[0]:
            if isinstance(s, str) and "backpack_type" in s:
                bt = json.loads(s)["backpack_type"]
                cell = (bt.get("9") or {}).get("sid", {}).get("11")
                if cell is not None:
                    cells.append(cell)
assert cells and cells[-1]["iid"] == 0, ("扣光应推 iid=0 删除", cells)
print("G2 OK：145 删除信号 iid=0（修复 take() 整叠扣光的 ×0 残留）")

# ---- G3 不足 → 65535，不扣不发 ----
c18 = FakeConn({
    "items": {"1115": {"a": 5, "slot": 11, "bp": 9}},
    "item_slot_next": 20, "roles_owned": [], "levels": {},
})
H.h_role_shop(c18, [[272], [66, 2, 1]], [], [], [])
rs = [u32 for m, u32, _, _ in c18.pushes if m == R.C_ROLE_SHOP]
assert rs and rs[-1][0][0] == 65535, ("不足应回 65535", rs)
assert IT.count(c18, 1115) == 5 and 66 not in c18.state["roles_owned"]
print("G3 OK：推薦状不足 → 65535，不扣物品不发角色")

# ---- G4 券混合：tab0 行（专属推薦状 590 + 誰でも推薦状 1000 ×10 = need 600）
# （客户端 UICharExchange：先扣专属、不够部分用免换券补；券 id 由
#  system_define 15/16 定：tab0=1000 / tab1=999 / tab2 无券）----
row0 = next(r for r in _RS["rows"] if r["notify"] & 4)
part = row0["need"] - 10
c19 = FakeConn({
    "items": {str(row0["item"]): {"a": part, "slot": 11, "bp": 9},
              "1000": {"a": 10, "slot": 12, "bp": 9}},
    "item_slot_next": 20, "roles_owned": [], "levels": {},
})
H.h_role_shop(c19, [[272], [row0["role"], 0, 1]], [], [], [])
rs = [u32 for m, u32, _, _ in c19.pushes if m == R.C_ROLE_SHOP]
assert rs and rs[-1][0][0] == 528, rs
assert IT.count(c19, row0["item"]) == 0 and IT.count(c19, 1000) == 0
assert row0["role"] in c19.state["roles_owned"]
print("G4 OK：专属 %s×%s + 券 1000×10 混合扣费 → 528（role=%s）"
      % (row0["item"], part, row0["role"]))

# ---- G5 ×2 次数：need×2 全额扣 + 第 2 只 = 複製体（2026-10-12 晚实机修）----
# 用户实机：要請×33 扣了 33 份材料只拿到 1 只。客户端 RolePool 是
# {pid: RoleData} 实例表（GetRolePid 实锤）——×N = N 个独立实例：
# 本体 pid=rid/uid=role-local-66，複製体 pid=1e9+serial/uid=role-local-66#n。
c20 = FakeConn({
    "items": {"1115": {"a": 40, "slot": 11, "bp": 9}},
    "item_slot_next": 20, "roles_owned": [], "levels": {},
})
H.h_role_shop(c20, [[272], [66, 2, 2]], [], [], [])
rs = [u32 for m, u32, _, _ in c20.pushes if m == R.C_ROLE_SHOP]
assert rs and rs[-1][0][0] == 528, rs
assert IT.count(c20, 1115) == 0, "×2 应扣 40"
assert c20.state["role_dupes"]["66"] == ["role-local-66#1"], \
    ("×2 应有 1 个複製体", c20.state.get("role_dupes"))
pl = PD.roles_payload(c20)
assert set(pl.keys()) == {"66", str(1000000000)}, ("实体表应有 2 只", pl.keys())
assert pl["66"]["uid"] == "role-local-66" and \
    pl[str(1000000000)]["uid"] == "role-local-66#1", "实例 uid 必须各不同"
lvs = [s for m, u32, _, strs in c20.pushes if m == R.C_LEVEL
       for row in (strs or []) for s in row if "levels" in s]
assert lvs and "role-local-66#1" in lvs[-1], ("複製体要有等级实体", lvs[-1:])
print("G5 OK：要請 ×2 → 扣 40 + 本体/複製体 2 只（pid=1000000000，等级实体齐）")

# ---- G7 已拥有角色要請：加複製体 + **每次都要回 528**（获取动画 + 列表
#      计数即时刷新——2026-10-12 深夜二修：曾"只首次回"导致无动画/计数不刷，
#      用户实机否决）----
c20b = FakeConn({
    "items": {"1115": {"a": 20, "slot": 11, "bp": 9}},
    "item_slot_next": 20, "roles_owned": [66], "levels": {},
})
H.h_role_shop(c20b, [[272], [66, 2, 1]], [], [], [])
rs = [u32 for m, u32, _, _ in c20b.pushes if m == R.C_ROLE_SHOP]
assert rs and rs[-1][0][0] == 528 and rs[-1][1][0] == 66, \
    ("已拥有要請也要回 528（获取动画/计数刷新）", rs)
assert len(c20b.state["role_dupes"]["66"]) == 1, c20b.state.get("role_dupes")
assert IT.count(c20b, 1115) == 0, "材料照扣"
lvpushes = [m for m, u32, _, _ in c20b.pushes if m == R.C_LEVEL]
assert lvpushes, "複製体等级实体照推"
print("G7 OK：已拥有要請 → 複製体+1、回 528（动画/即时刷新）")

# ---- G6 未知 role → 65535 ----
c21 = FakeConn({"items": {}, "item_slot_next": 20,
                "roles_owned": [], "levels": {}})
H.h_role_shop(c21, [[272], [999999, 0, 1]], [], [], [])
rs = [u32 for m, u32, _, _ in c21.pushes if m == R.C_ROLE_SHOP]
assert rs and rs[-1][0][0] == 65535, rs
print("G6 OK：不在表内的 role → 65535")

print()
print("============ H) 複製体消耗/晋升（训练素材） ============")
import rewards as RW

# H1 一次训练吃 2 只同名複製体（62105 吃 66#1、66#2）——都被消耗，
#    经验=2 份（350000×2），米拉=2 份（50000×2），复製体清空
c22 = FakeConn({
    "items": {}, "item_slot_next": 20,
    "roles_owned": [62105, 66],
    "role_dupes": {"66": ["role-local-66#1", "role-local-66#2"]},
    "role_dupe_serial": 2,
    "currencies": {"16": [200000, 0]},
    "levels": {},
})
H.h_role(c22, [[261], []], [], [], [["role-local-62105",
                                     "role-local-66#1",
                                     "role-local-66#2"]])
r517 = [u32 for m, u32, _, _ in c22.pushes
        if m == R.C_ROLE and u32 and u32[0] and u32[0][0] == 517]
assert r517 and r517[-1][1][0] == 1, ("应回 517 成功", r517)
assert c22.state["role_dupes"]["66"] == [], \
    ("2 只複製体都应被消耗", c22.state.get("role_dupes"))
assert 66 in c22.state["roles_owned"], "本体未动"
lv_after = c22.state["role_lv"]["role-local-62105"]   # 等级账 = 按实例 uid
assert lv_after["lv"] > 1 or lv_after["xp"] > 0, \
    ("700000 经验应从 lv1 抬起来或入 xp", lv_after)
assert c22.state["currencies"]["16"][0] == 100000, \
    ("米拉应扣 2 份", c22.state["currencies"])
print("H1 OK：训练吃 2 只同角色複製体 → 全消耗（米拉 -100000，经验 2 份入账）")

# H2 本体被吃且还有複製体 → 不再晋升（2026-10-27 独立 UID）：
#    本体 UID 消失、角色仍归账号，剩下 #3/#4 各自保留。
c23 = FakeConn({
    "items": {}, "item_slot_next": 20,
    "roles_owned": [62105, 66],
    "role_dupes": {"66": ["role-local-66#3", "role-local-66#4"]},
    "role_dupe_serial": 4,
    "currencies": {"16": [200000, 0]},
    "levels": {},
})
H.h_role(c23, [[261], []], [], [], [["role-local-62105", "role-local-66"]])
assert 66 in c23.state["roles_owned"], "有複製体时角色应保留"
assert c23.state["role_dupes"]["66"] == ["role-local-66#3",
                                         "role-local-66#4"], \
    ("本体被删不应吃掉/晋升複製体", c23.state.get("role_dupes"))
assert "66" in (c23.state.get("role_base_gone") or []), \
    ("应记本体已移除", c23.state.get("role_base_gone"))
_ri23 = [u for _p, u, r in PD.role_instances(c23) if r == 66]
assert _ri23 == ["role-local-66#3", "role-local-66#4"], _ri23
print("H2 OK：本体被消耗 + 複製体在 → 本体 UID 消失，複製体各自保留")

# H3 本体被吃且无複製体 → 角色移除（含 deploy 清理）
c24 = FakeConn({
    "items": {}, "item_slot_next": 20,
    "roles_owned": [62105, 66], "deploy": [62105, 66],
    "role_dupes": {}, "role_dupe_serial": 4,
    "currencies": {"16": [200000, 0]},
    "levels": {},
})
H.h_role(c24, [[261], []], [], [], [["role-local-62105", "role-local-66"]])
assert 66 not in c24.state["roles_owned"], "无複製体时角色应移除"
assert 66 not in (c24.state.get("deploy") or []), "deploy 里也要清"
print("H3 OK：本体被吃且无複製体 → 角色移除 + deploy 清理")

# H4 同角色複製体**可以**当素材（2026-11-01 原版规则：同名角色 =
#    彩虹咪西 + 红猫 + 黑猫；训练里同名素材正常消耗/给经验并升战技）
c25 = FakeConn({
    "items": {}, "item_slot_next": 20,
    "roles_owned": [66],
    "role_dupes": {"66": ["role-local-66#5"]},
    "role_dupe_serial": 5,
    "currencies": {"16": [200000, 0]},
    "levels": {},
})
ok, info = RW.train_role(c25, "role-local-66", ["role-local-66#5"])
assert ok, ("同名複製体应可当训练素材", info)
assert c25.state["role_dupes"]["66"] == [], "同名素材应被消耗"
assert "gain=0" not in info, ("同名素材应正常给经验", info)
print("H4 OK：同名複製体可当训练素材（正常消耗/给经验）")

print()
print("============ I) 覚醒/昇格（S_ROLE 262 → 518） ============")

# I1 成功（Normal）：62105 满级 + 5×同稀有度素材；roll=1 必过
#    费用 650000 米拉（cost 30005）；成功变身 62106（★6）
_ADV0 = {"items": {"90501": {"a": 1, "slot": 30, "bp": 8},
                   "308006": {"a": 1, "slot": 31, "bp": 8}},
         "item_slot_next": 40,
         "roles_owned": [62105, 55], "deploy": [62105, 55],
         "role_dupes": {"55": ["role-local-55#%d" % i for i in range(1, 6)]},
         "role_dupe_serial": 5,
         "role_lv": {"62105": {"lv": 30, "xp": 0}},
         "orbments": {"role-local-62105": {"master_iid": 90501,
                                           "master_sid": 30,
                                           "iids": {"3": 308006},
                                           "slots": {"3": 25}}},
         "currencies": {"16": [5000000, 0]}}
c26 = FakeConn(copy.deepcopy(_ADV0))
ok, info = RW.advance_role(c26, "role-local-62105",
                           ["role-local-55#%d" % i for i in range(1, 6)],
                           atype=1, roll=1)
assert ok, ("应成功", info)
assert 62105 not in c26.state["roles_owned"] and 62106 in c26.state["roles_owned"], \
    c26.state["roles_owned"]
assert c26.state["deploy"] == [62106, 55], ("deploy 应换新形态", c26.state["deploy"])
assert c26.state["currencies"]["16"][0] == 5000000 - 650000, c26.state["currencies"]
assert c26.state["role_dupes"]["55"] == [], "素材应全消耗"
assert "62105" not in c26.state["role_lv"], "旧形态等级账应清"
# ⚠️ 导力器记账**保留**（同 uid 同導力器，石英继续装备；2026-10-12 深夜
# 实机修：曾 pop 掉把石英退回背包 → 用户报"觉醒以后回路全部不见了"）
assert (c26.state.get("orbments") or {}).get("role-local-62105", {}).get("master_iid") == 90501, \
    ("変身后导力器账应保留", c26.state.get("orbments"))
# ⚠️ 变身必须**保留旧 uid**（客户端拿 _oldBaseRole.uid 回查新形态；
# 换 uid 会 GetRole null → NRE → 覚醒面板卡死，2026-10-12 深夜实机）
assert c26.state.get("role_uid_override") == {"62106": "role-local-62105"}, \
    ("变身应记录 uid 覆写", c26.state.get("role_uid_override"))
pl26 = PD.roles_payload(c26)
assert pl26["62106"]["uid"] == "role-local-62105" and \
    pl26["62106"]["id"] == 62106, pl26["62106"]
assert PD.uid_index(c26).get("role-local-62105") == (62106, False), \
    PD.uid_index(c26)
assert PD.base_uid_of(c26, 62106) == "role-local-62105"
# 导力器同步载荷的 key 也必须是角色 uid（否则客户端导力器页 null 异常）
ob26 = json.loads(H._orbment_payload(c26))["orbments"]
assert "role-local-62105" in ob26 and "role-local-62106" not in ob26, \
    ("orbment 载荷 key 要用实例 uid", list(ob26.keys())[-4:])
assert ob26["role-local-62105"]["master_quartz_sid"] == 30, ob26["role-local-62105"]
print("I1 OK：覚醒成功 62105→62106（uid/导力器账均保留，石英没被卸下）")

# I2 失败（roll=100 > 20% 基础）：素材+米拉照扣，角色不变身
c27 = FakeConn(copy.deepcopy(_ADV0))
ok, info = RW.advance_role(c27, "role-local-62105",
                           ["role-local-55#%d" % i for i in range(1, 6)],
                           atype=1, roll=100)
assert not ok, info
assert 62105 in c27.state["roles_owned"] and 62106 not in c27.state["roles_owned"]
assert c27.state["role_dupes"]["55"] == [], "失败素材也消耗"
assert c27.state["currencies"]["16"][0] == 5000000 - 650000
print("I2 OK：覚醒失败 → 素材/米拉消耗、不变身（原版挑战制）")

# I3 加成素材：role 13205（同 group 6601，_upgradeBonusChance=100）→
#    20+100=120→100% 必成（roll=100 也过）
c28 = FakeConn(copy.deepcopy(_ADV0))
c28.state["roles_owned"] = [62105, 13205]
c28.state["role_dupes"] = {}
ok, info = RW.advance_role(c28, "role-local-62105",
                           ["role-local-13205"], atype=1, roll=100)
assert ok and "chance=100%" in info, (ok, info)
assert 62106 in c28.state["roles_owned"]
print("I3 OK：同系列素材 +100%% → 100%% 必成（%s）" % info.split(" mats=")[0])

# I4 handler 层：h_role 262 → 先回 518[1] 再推 513；成功拿到新形态
c29 = FakeConn(copy.deepcopy(_ADV0))
c29.state["roles_owned"] = [62105, 13205]
c29.state["role_dupes"] = {}
H.h_role(c29, [[262], [0, 1]], [], [], [["role-local-62105", "role-local-13205"]])
r518 = [u32 for m, u32, _, _ in c29.pushes
        if m == R.C_ROLE and u32 and u32[0] and u32[0][0] == 518]
assert r518 and r518[-1][1][0] == 1, ("应回 518 成功", r518)
seq = [(m, u32[0][0]) for m, u32, _, _ in c29.pushes
       if m == R.C_ROLE and u32 and u32[0]]
i518 = seq.index((R.C_ROLE, 518))
assert (R.C_ROLE, 513) in seq and seq.index((R.C_ROLE, 513)) > i518, seq
assert 62106 in c29.state["roles_owned"]
print("I4 OK：262 → 518[1] 先到、513 随后（面板 FX 后角色列表即刷新）")

# I5 门槛/坏请求：等级不足 → 拒绝；空素材 → 拒绝（都回 518[0]）
c30 = FakeConn(copy.deepcopy(_ADV0))
c30.state["role_lv"] = {}          # 无等级账 → 默认 lv1 < 30
ok, info = RW.advance_role(c30, "role-local-62105",
                           ["role-local-55#1"], atype=1, roll=1)
assert not ok and "等级" in info, (ok, info)
ok2, _ = RW.advance_role(c30, "role-local-62105", [], atype=1, roll=1)
assert not ok2
print("I5 OK：等级不足/空素材 → 拒绝（%s）" % info)

print()
print("============ I2) 究极觉醒（type=2）素材规则 ============")

# I6 同组+rank 素材（6606★6 普通リィシャ，组 6601 rank1）→ 必须放行
#    （客户端 IsSpecialConsumable 第二条；2026-10-12 实锤：只查
#     special_upgrade_roles 会把用户合法素材错拒 → 显示"究极觉醒失败"）
_SPC0 = {"items": {}, "item_slot_next": 20,
         "roles_owned": [62106, 6606],
         "role_dupes": {"6606": ["role-local-6606#1"]},
         "role_dupe_serial": 80,
         "role_uid_override": {"62106": "role-local-62105"},
         "role_lv": {"62106": {"lv": 30, "xp": 0}},
         "currencies": {"16": [3000000, 0]},
         "levels": {}}
c32 = FakeConn(copy.deepcopy(_SPC0))
ok, info = RW.advance_role(c32, "role-local-62105", ["role-local-6606#1"],
                           atype=2, roll=100)
assert ok, ("同组素材的究极觉醒应成功（必成）", info)
assert 62107 in c32.state["roles_owned"] and 62106 not in c32.state["roles_owned"], \
    c32.state["roles_owned"]
assert c32.state["currencies"]["16"][0] == 3000000 - 1200000, c32.state["currencies"]
assert c32.state["role_dupes"]["6606"] == [], "素材应消耗"
assert c32.state.get("role_uid_override") == {"62107": "role-local-62105"}
# I8 究极觉醒后的等级起步（2026-10-12 深夜修"究极觉醒结束以后 1 级的
#    リィシャ属性不太对"）：新形态 62107 等级组 201 = [LvMin 30, LvMax 32]
#    → 必须回 30（原实现只 pop 旧条目 → payload level=1、属性按 1 级算）
assert (c32.state.get("role_lv") or {}).get("role-local-62105") == {"lv": 30, "xp": 0}, \
    ("変身后新形态应从 LvMin=30 起步（键=实例 uid）", c32.state.get("role_lv"))
assert PD.role_def(62107, c32)["level"] == 30, PD.role_def(62107, c32)["level"]
print("I6 OK：究极觉醒 62106→62107（同组素材放行、uid 链保留、米拉 -1200000、"
      "等级回 LvMin=30）")

# I7 非同类素材（66：组 64、rank 0）→ 拒绝、分文不扣
c33 = FakeConn(copy.deepcopy(_SPC0))
c33.state["role_dupes"] = {"66": ["role-local-66#1"]}
ok, info = RW.advance_role(c33, "role-local-62105", ["role-local-66#1"],
                           atype=2, roll=1)
assert not ok, ("异组素材应拒绝", info)
assert c33.state["currencies"]["16"][0] == 3000000, "拒绝不扣米拉"
assert c33.state["role_dupes"]["66"] == ["role-local-66#1"], "拒绝不扣素材"
assert 62106 in c33.state["roles_owned"] and 62107 not in c33.state["roles_owned"]
print("I7 OK：异组素材究极觉醒 → 拒绝（无消费、角色不变）")

print()
print("============ J) 变身角色脱石英 → 561 推变身后 pid ============")

# J1（回归，2026-10-12 深夜实机"回路脱下后属性没有正确扣减"）：273 的
# rid 反查曾用 uid.rsplit → 变身后推**幽灵条目**（roles_data 键=旧 rid 62105
# + uid 重复），真条目（pid 62106）保持未更新的旧数据 → 槽位对了、属性没扣。
c31 = FakeConn({
    "items": {"90501": {"a": 1, "slot": 30, "bp": 8}},
    "item_slot_next": 40,
    "roles_owned": [62106, 302],
    "role_uid_override": {"62106": "role-local-62105"},
    "orbments": {"role-local-62105": {"master_iid": 90501, "master_sid": 30,
                                      "iids": {}, "slots": {}}},
    "role_lv": {},
})
H.h_orbment(c31, [[273], [0]], [], [], [["role-local-62105"]])
pay = [json.loads(s) for m, u32, _, strs in c31.pushes
       if m == R.C_ROLE and u32 and u32[0] and u32[0][0] == 561
       for row in strs for s in row]
assert pay, "273 后应推 561"
rd561 = pay[-1]["roles_data"]
assert "62106" in rd561 and "62105" not in rd561, \
    ("561 键必须是变身后 pid（幽灵条目回归）", list(rd561.keys()))
assert rd561["62106"]["uid"] == "role-local-62105", rd561["62106"]["uid"]
assert rd561["62106"]["quartz"][0] == 0, ("0 标记要带上", rd561["62106"]["quartz"])
print("J1 OK：变身角色脱石英 → 561 推 pid=62106、quartz[0]=0（幽灵条目修复）")

print()
print("============ K) 邮件角色附件：×N = N 实例 ============")

# K1 已拥有 ×4 → 4 个複製体（本体已在）
cK = FakeConn({"items": {}, "item_slot_next": 20,
               "roles_owned": [62106], "levels": {}})
H._mail_grant(cK, {"role": {"62106": 4}})
assert len(cK.state["role_dupes"]["62106"]) == 4, cK.state.get("role_dupes")
plK = PD.roles_payload(cK)
assert sum(1 for v in plK.values() if v["id"] == 62106) == 5, \
    ("应为本体+4 複製体", sum(1 for v in plK.values() if v["id"] == 62106))
print("K1 OK：mailrole 已拥有 ×4 → 4 複製体（共 5 实体）")

# K2 新角色 ×3 → 本体 + 2 複製体
cK2 = FakeConn({"items": {}, "item_slot_next": 20,
                "roles_owned": [], "levels": {}})
H._mail_grant(cK2, {"role": {"66": 3}})
assert 66 in cK2.state["roles_owned"], cK2.state
assert len(cK2.state["role_dupes"]["66"]) == 2, cK2.state.get("role_dupes")
print("K2 OK：mailrole 新角色 ×3 → 本体 + 2 複製体")

print()
print("============ L) 着替（270）/ 衣装強化（262 type=3） ============")

# L1 role_def 的 avatar 字典 + 着替查表（客户端换装按钮门槛 = 这个字典；
#    2026-10-12 深夜修"着替功能里还是不能换装"）
_L0 = {"items": {}, "item_slot_next": 30,
       "roles_owned": [6606, 62107, 55],
       "deploy": [62107, 6606],
       "role_dupes": {"62107": ["role-local-62107#1"]},
       "role_dupe_serial": 90,
       "role_uid_override": {"62107": "role-local-62105"},
       "role_lv": {"6606": {"lv": 30, "xp": 123}},
       "currencies": {"16": [5000000, 0]},
       "levels": {}}
c40 = FakeConn(copy.deepcopy(_L0))
av40 = PD.role_def(6606, c40).get("avatar")
assert av40 == {"6601": 0, "62101": 0}, \
    ("同组装扮 id 都应在字典（客户端按钮门槛）", av40)
av40b = PD.role_def(62107, c40).get("avatar")
assert av40b == {"6601": 0, "62101": 0}, av40b
# AvatarLookUp[6601][6606]：6601→6606（自己档位）、62101→62106（制服★6）
assert RW.avatar_switch_target(c40, 6606, 62101) == 62106
# AvatarLookUp[6601][6607]（覚醒 1 档）：62101→62107、6601→6607（跨装扮同档互换）
assert RW.avatar_switch_target(c40, 62107, 6601) == 6607
assert RW.avatar_switch_target(c40, 62107, 62101) == 62107
assert RW.avatar_owned(c40, 6606, 62101) and RW.avatar_owned(c40, 62107, 6601)
assert not RW.avatar_owned(c40, 6606, 13201), "未拥有的装扮不算"
print("L1 OK：avatar 字典 {6601:0,62101:0}；查表 6606档62101→62106 / 6607档6601→6607")

# L2 handler 层 270：6606 着替成制服（62106）——**先推同步再回 528**
#    （面板收到 528 立即 GetRole(uid) 重读）、uid/等级原样搬、旧装扮 id 进收藏账
c41 = FakeConn(copy.deepcopy(_L0))
H.h_role(c41, [[270], [62101]], [], [], [["role-local-6606"]])
assert 62106 in c41.state["roles_owned"] and 6606 not in c41.state["roles_owned"], \
    c41.state["roles_owned"]
assert c41.state["deploy"] == [62107, 62106], c41.state["deploy"]
assert c41.state.get("role_uid_override", {}).get("62106") == "role-local-6606"
assert (c41.state.get("role_lv") or {}).get("role-local-6606") == {"lv": 30, "xp": 123}, \
    ("着替等级应原样搬（keep_level，键=实例 uid）", c41.state.get("role_lv"))
_un = c41.state.get("avatar_unlock") or []
assert 62101 in _un and 6601 in _un, ("旧/新装扮 id 都要进收藏账", _un)
_cmds = [u[0][0] for _m, u, _x, _s in c41.pushes]
assert 513 in _cmds and 528 in _cmds and _cmds.index(513) < _cmds.index(528), \
    ("必须先推角色同步再回 528", _cmds)
_s528 = [s for _m, u, _x, s in c41.pushes if u[0][0] == 528][-1]
assert _s528 == [["role-local-6606"]], _s528
# 换回去还能换：收藏账里有 6601 → 62106 档 6601→6606
assert RW.avatar_switch_target(c41, 62106, 6601) == 6606
assert RW.avatar_owned(c41, 62106, 6601)
print("L2 OK：270 着替 6606→62106（513 先行、等级搬移、收藏账含 6601/62101、可换回）")

# L3 非法 270（没拥有的装扮 id）→ 不变身、仍回 528（客户端关转圈）
c42 = FakeConn(copy.deepcopy(_L0))
H.h_role(c42, [[270], [13201]], [], [], [["role-local-6606"]])
assert 6606 in c42.state["roles_owned"] and 62106 not in c42.state["roles_owned"]
assert [u[0][0] for _m, u, _x, _s in c42.pushes][-1] == 528
print("L3 OK：未拥有装扮 270 → 拒绝换装（仍回 528 防卡 loading）")

# L4 衣装強化（262 type=3）：62106 花 62135×1 + 1,200,000 米拉（同 30101 行）
#    → 衣装等级 0→1，role_def 的 avatar 字典同步升温
c43 = FakeConn(copy.deepcopy(_L0))
c43.state["roles_owned"] = [62106, 62135]
c43.state["deploy"] = []
# 30101 行 condition1=Lv30（客户端同款门槛）
c43.state["role_lv"] = {"62106": {"lv": 30, "xp": 0}}
ok, info = RW.advance_role(c43, "role-local-62106", ["role-local-62135"],
                           atype=3, roll=1)
assert ok, ("衣装強化应成功", info)
assert c43.state.get("avatar_lv") == {"62101": 1}, c43.state.get("avatar_lv")
assert 62135 not in c43.state["roles_owned"], "素材应消耗"
assert c43.state["currencies"]["16"][0] == 5000000 - 1200000, c43.state["currencies"]
assert PD.role_def(62106, c43).get("avatar") == {"62101": 1}, \
    PD.role_def(62106, c43).get("avatar")
# 封顶：已满 5 → 再强化拒绝、分文不扣
c44 = FakeConn(copy.deepcopy(_L0))
c44.state["roles_owned"] = [62106, 62135]
c44.state["role_lv"] = {"62106": {"lv": 30, "xp": 0}}
c44.state["avatar_lv"] = {"62101": 5}
ok2, info2 = RW.advance_role(c44, "role-local-62106", ["role-local-62135"],
                             atype=3, roll=1)
assert not ok2 and "已满" in info2, info2
assert c44.state["currencies"]["16"][0] == 5000000, "已满拒绝时不扣米拉"
print("L4 OK：衣装強化 62101 lv0→1（-62135、-1,200,000 米拉）；lv5 已满拒绝")

print()
print("============ M) 複製体独立等级 + ミッシィ效果 + 背包/商店（深夜7批） ============")

# M1 等级按实例 uid 独立：本体加经验 → 複製体不受影响（2026-10-12 深夜7
#    用户："重复的リィシャ应该算单独的个体，不能我升级一个其他全部升级"）
_M0 = {"items": {}, "item_slot_next": 8,
       "roles_owned": [62107],
       "role_dupes": {"62107": ["role-local-62107#1", "role-local-62107#2"]},
       "role_dupe_serial": 2,
       "role_uid_override": {"62107": "role-local-62105"},
       "role_lv": {"role-local-62105": {"lv": 30, "xp": 0}},
       "currencies": {"16": [0, 0]}, "levels": {}}
c50 = FakeConn(copy.deepcopy(_M0))
# 组 201 的 Lv30→31 需要 1,348,366 xp（cap30），给 1.5M 稳升一级
_old, _new, _ups = RW.add_role_exp(c50, 62107, 1500000)
assert _new > 30, ("本体应升级", _old, _new)
pl50 = PD.roles_payload(c50)
lv_by_uid = {v["uid"]: v["level"] for v in pl50.values() if v["id"] == 62107}
assert lv_by_uid["role-local-62105"] == _new, lv_by_uid
assert lv_by_uid["role-local-62107#1"] == 30 and \
    lv_by_uid["role-local-62107#2"] == 30, lv_by_uid
print("M1 OK：複製体等级独立（本体 Lv%s，複製体仍 Lv30）" % _new)

# M2 紫猫（21 バイオレット）：训练 → 潜在力 HP/STR/DEF 随机 +1 点/只
_M2 = {"items": {}, "item_slot_next": 8,
       "roles_owned": [62105, 21],
       "role_dupes": {"21": ["role-local-21#1", "role-local-21#2"]},
       "role_dupe_serial": 2,
       "currencies": {"16": [500000, 0]}, "levels": {}}
c51 = FakeConn(copy.deepcopy(_M2))
ok, info = RW.train_role(c51, "role-local-62105",
                         ["role-local-21#1", "role-local-21#2"])
assert ok, info
ab = (c51.state.get("role_attr_bonus") or {}).get("role-local-62105") or {}
assert sum(int(v) for v in ab.values()) == 2, ("2 只紫猫=2 点潜在力", ab)
assert all(int(k) in (2, 6, 7) for k in ab), ab
pl51 = PD.role_def(62105, c51, "role-local-62105")
assert pl51.get("attr_bonus") == ab, (pl51.get("attr_bonus"), ab)
print("M2 OK：紫猫×2 训练 → 潜在力 +2 点（%s），载荷 attr_bonus 同步" % ab)

# M3 红猫（91 グレン）：训练 → 战技等级必升（skill._nextLevel 链推进）；
#    ⚠️ 且必须升在**客户端可见**的战技上（复刻 GetCrafts 条件；用户实机
#    "红猫后面吃没效果" = 升到了不可见行 → 面板 diff 空 → 无动画）
def _vis6601(server):
    ch = RW._skill_chains()
    cl = RW._craft_learn()

    def grp(s):
        return int((ch.get(str(s)) or {}).get("grp") or s)

    def has(lst, sk):
        g = grp(sk)
        return any(grp(x) == g for x in lst)

    out = []
    for row in (cl.get("6601") or []):
        sk = int(row[0])
        ok = True
        for i in (1, 2, 3):
            c, p = int(row[i * 2 - 1]), int(row[i * 2])
            if c == 1 and 6 < p:
                ok = False
            elif c == 3 and not has(server, sk):
                ok = False
            elif c == 4 and 62101 != p:
                ok = False
            elif c == 5:
                ok = False
        if not ok or has(out, sk):
            continue
        g = grp(sk)
        out.append(next((s for s in server if grp(s) == g), sk))
    return out


_M3 = {"items": {}, "item_slot_next": 8,
       "roles_owned": [62105, 91],
       "role_dupes": {"91": ["role-local-91#1"]},
       "role_dupe_serial": 1,
       "currencies": {"16": [500000, 0]}, "levels": {}}
c52 = FakeConn(copy.deepcopy(_M3))
vis_before = _vis6601([int(x) for x in PD.craft_data(c52)["6601"]["crafts"]])
ok, info = RW.train_role(c52, "role-local-62105", ["role-local-91#1"])
assert ok, info
sw52 = (c52.state.get("craft_swap") or {}).get("6601") or {}
assert len(sw52) == 1, sw52
vis_after = _vis6601([int(x) for x in PD.craft_data(c52)["6601"]["crafts"]])
vis_diff = [x for x in vis_after if x not in vis_before]
assert len(vis_diff) == 1 and int(list(sw52.values())[0]) in vis_diff, \
    (sw52, vis_diff)
# 连升 3 次都要可见（回归"后面吃没效果"）
for _ in range(3):
    _vb = _vis6601([int(x) for x in PD.craft_data(c52)["6601"]["crafts"]])
    RW.craft_upgrade_once(c52, 62105)
    _va = _vis6601([int(x) for x in PD.craft_data(c52)["6601"]["crafts"]])
    assert len([x for x in _va if x not in _vb]) == 1, (_vb, _va)
print("M3 OK：红猫训练 → 战技升级全部命中可见列表（连续 4 次各 1 项）")

# M4 蓝猫（41 アクア）：30% 概率战技升级（注入确定性随机：必中 / 必不中）
class _FakeRnd:
    def __init__(self, v):
        self.v = v

    def random(self):
        return self.v

    def randint(self, a, b):
        return a


_M4 = {"items": {}, "item_slot_next": 8,
       "roles_owned": [62105, 41],
       "role_dupes": {"41": ["role-local-41#1", "role-local-41#2"]},
       "role_dupe_serial": 2,
       "currencies": {"16": [500000, 0]}, "levels": {}}
c53 = FakeConn(copy.deepcopy(_M4))
_save_rnd = RW._RND
try:
    RW._RND = _FakeRnd(0.0)
    RW.train_role(c53, "role-local-62105", ["role-local-41#1"])
    RW._RND = _FakeRnd(0.99)
    RW.train_role(c53, "role-local-62105", ["role-local-41#2"])
finally:
    RW._RND = _save_rnd
sw53 = (c53.state.get("craft_swap") or {}).get("6601") or {}
assert len(sw53) == 1, ("必中 1 次、必不中 1 次 → 恰 1 个升级", sw53)
print("M4 OK：蓝猫 30% 独立判定（roll 0.0 中 / 0.99 不中 → 恰 1 次升级）")

# M5 リュック→倉庫 转移（S_BACKPACK 25 → 26 + 145）
_M5 = {"items": {"131": {"a": 50, "slot": 4, "bp": 2}},
       "item_slot_next": 9, "levels": {}}
c54 = FakeConn(copy.deepcopy(_M5))
H.h_backpack(c54, [[25], [1, 2, 4, 50]], [[99]], [], [])
# 深夜10：搬回倉庫按物品类挑页签——131 是素材 → StorageMaterial(5)
assert c54.state["items"]["131"]["bp"] == 5, c54.state["items"]
_p54 = c54.pushes
_cmds54 = [u[0][0] for m, u, _x, _s in _p54]
assert _cmds54[-1] == 26 and 145 in _cmds54, _cmds54
_u26 = [u64 for u32, u64 in c54.uint64s if u32[0][0] == 26][-1]
assert _u26[0][0] == 99, ("26 应回显 AsyncOp id", _u26)
# ⚠️ strings 桶必须在（Backpack RT 无条件 pop_string_array；缺桶整包被丢 →
# _waitForExchangeReply 锁死 → "第二次开始点按钮没反应"）
_p26 = [p for p in _p54 if p[1][0][0] == 26][-1]
assert _p26[3] is not None, ("26 必须带 strings 桶", _p26)
info54 = json.loads(H.backpack_info_json(c54))
assert info54[0][1] == 0 and info54[1][1] == 1, ("リュック 0 / 倉庫 1", info54[:2])
print("M5 OK：リュック→倉庫 转移（bp 2→5 按类、推 145、回 26 回显 id=99）")

# M6 背包计数键空间（BackpackType：[1]=リュック [2]=倉庫 [5]=石英 [6]=未鉴定
#    [7]=灵魂 —— 物品的 bp 是 ClientBackpackType，必须换算，之前错位）
c55 = FakeConn({"items": {
    "75051": {"a": 1, "slot": 1, "bp": 2},
    "131": {"a": 50, "slot": 2, "bp": 2},
    "308006": {"a": 1, "slot": 3, "bp": 8},
    "1014": {"a": 34, "slot": 4, "bp": 9},
    "75153": {"a": 2, "slot": 5, "bp": 6},
}, "item_slot_next": 9, "levels": {}})
info55 = json.loads(H.backpack_info_json(c55))
assert info55[0][1] == 2, ("リュック(键1) 应 2 件", info55[0])
assert info55[1][1] == 0 and info55[1][0] == 100, ("倉庫(键2) 0/100", info55[1])
assert info55[4][1] == 1, ("石英(键5)", info55[4])
assert info55[5][1] == 1, ("未鉴定(键6)", info55[5])
assert info55[6][1] == 1, ("灵魂(键7)", info55[6])
print("M6 OK：背包计数键空间正确（リュック2/倉庫0/石英1/未鉴定1/灵魂1）")

# M7 耀晶片卖却（S_SHOP 259 → 515）：1810×5 = 地耀晶片 -5、米拉 +20×5
import items as _IT7
c56 = FakeConn({"items": {}, "item_slot_next": 5,
                "currencies": {"16": [1000, 0], "32": [1000, 0]}, "levels": {}})
H.h_shop(c56, [[259], [1810]], [], [], [["5"]])
_cmds56 = [u[0][0] for m, u, _x, _s in c56.pushes]
assert 515 in _cmds56 and 65535 not in _cmds56, _cmds56
assert c56.state["currencies"]["32"][0] == 995, c56.state["currencies"]
assert c56.state["currencies"]["16"][0] == 1100, c56.state["currencies"]
print("M7 OK：耀晶片卖却 1810×5 → 地耀晶片 -5、米拉 +100、回 515")

# M8 ゲンテン购买（257）回归：1101 = 200 地耀晶片 → 防御1 x1，清单 513 回显
c57 = FakeConn({"items": {}, "item_slot_next": 5,
                "currencies": {"32": [1000, 0]}, "levels": {}})
H.h_shop(c57, [[257], [1101]], [], [], [["1"]])
assert c57.state["currencies"]["32"][0] == 800, c57.state["currencies"]
assert _IT7.count(c57, 300001) == 1, c57.state.get("items")
_cmds57 = [u[0][0] for m, u, _x, _s in c57.pushes]
assert 513 in _cmds57 and 65535 not in _cmds57, _cmds57
print("M8 OK：ゲンテン购买 1101 → 地耀晶片 -200、拿到防御1、回 513")

# M9 物品卖却（S_BACKPACK 3 SellReq → 4 SellRply）：素材按 _sell 得米拉；
#    石英按 _sellCost → セピスパウダーⅠ(501)×2/个（cost 170501 实锤）
c58 = FakeConn({"items": {"75051": {"a": 40, "slot": 3, "bp": 3}},
                "item_slot_next": 9, "currencies": {"16": [0, 0]}, "levels": {}})
H.h_backpack(c58, [[3], [2, 3, 75051, 40]], [[87]], [], [])
assert "75051" not in (c58.state.get("items") or {}), c58.state.get("items")
assert c58.state["currencies"]["16"][0] == 800, c58.state["currencies"]
_p4 = [p for p in c58.pushes if p[1][0][0] == 4][-1]
assert _p4[1][1][0] == 0 and _p4[3] is not None, _p4
_u4 = [u64 for u32, u64 in c58.uint64s if u32[0][0] == 4][-1]
assert _u4[0][0] == 87, _u4
c59 = FakeConn({"items": {"300001": {"a": 2, "slot": 5, "bp": 8}},
                "item_slot_next": 9, "currencies": {"16": [0, 0]}, "levels": {}})
H.h_backpack(c59, [[3], [8, 5, 300001, 2]], [[88]], [], [])
assert _IT7.count(c59, 501) == 4, ("石英卖却应得 501×2/个", c59.state.get("items"))
assert c59.state["currencies"]["16"][0] == 0, c59.state["currencies"]
print("M9 OK：卖却 素材→米拉800 / 石英→セピスパウダーⅠ×4（回 4+u64+strings）")

print()
print("============ N) 石英按份独立 + 转移 loc + 鉴定全条目 + 抽卡计数（深夜9批） ============")

# N1 石英同名叠加 + 强化拆一份（深夜10 改版）：发 2 份 → 一条 a=2；
#    强化 → 原槽=新石英×1（531 lookup 依赖）、余量旧石英×1 挪新槽
#    （用户："同名回路叠加" + "强化一个不应该把所有都强化了"）
c60 = FakeConn({"items": {}, "item_slot_next": 1, "currencies": {}, "levels": {}})
IT.grant(c60, 308001, 2)          # 妨害1 ×2
recs60 = IT._recs(c60, 308001)
assert len(recs60) == 1 and int(recs60[0][1]["a"]) == 2, recs60
slot_a = int(recs60[0][1]["slot"])
assert IT.replace_item(c60, slot_a, 308002, 308001)
assert IT.count(c60, 308002) == 1 and IT.count(c60, 308001) == 1, \
    (IT.count(c60, 308002), IT.count(c60, 308001))
_k60n, r60n = IT._rec_by_slot(c60, slot_a)
assert _k60n and IT._key_iid(_k60n) == 308002, ("新石英必须留在原槽", _k60n)
print("N1 OK：石英×2 叠加一条——强化拆出 1 份 → 槽%s=308002×1，余 308001×1"
      % slot_a)

# N2 石英转移（获得默认在倉庫 loc=3；2=リュック 3=倉庫 自由来回）：
#    type 8 恒在 + 所在处副本随 loc（用户："回路能不能进仓库"——可以）
c61 = FakeConn({"items": {}, "item_slot_next": 1, "currencies": {}, "levels": {}})
IT.grant(c61, 308001, 1)
_k61, r61 = IT._recs(c61, 308001)[0]
slot61 = int(r61["slot"])
assert sorted(IT.push_types(c61, 308001, r61)) == [3, 8], \
    ("获得默认在倉庫镜像", IT.push_types(c61, 308001, r61))
assert IT.exchange(c61, 2, 1, slot61, 1)          # 倉庫→リュック
_k61, r61 = IT._recs(c61, 308001)[0]
assert int(r61.get("loc") or 0) == 2, r61
assert sorted(IT.push_types(c61, 308001, r61)) == [2, 8], \
    IT.push_types(c61, 308001, r61)
assert IT.exchange(c61, 1, 2, slot61, 1)          # リュック→倉庫
_k61, r61 = IT._recs(c61, 308001)[0]
assert int(r61.get("loc") or 0) == 3, r61
print("N2 OK：石英转移 倉庫→リュック→倉庫（loc 3→2→3，type 8 恒在）")

# N3 鉴定 = itemdrop 全条目发放（原木の破片 参×2 → ルビー+セピア材×4 各×2）
c62 = FakeConn({"items": {"75153": {"a": 2, "slot": 3, "bp": 6}},
                "item_slot_next": 9, "currencies": {}, "levels": {}})
payload62, lines62 = RW.identify_all(c62)
assert payload62 is not None, "应有鉴定结果"
items62 = payload62["identify"]["item"]
assert int(items62.get("75251") or 0) == 2, items62
for probe in ("75201", "75202", "75203", "75204"):
    assert int(items62.get(probe) or 0) == 2, ("セピア材应×2/条目", probe, items62)
assert "75153" not in (c62.state.get("items") or {}), c62.state.get("items")
print("N3 OK：鉴定 75153×2 → 全条目发放（5 种 ×2）——「产出少」修复")

# N4 抽卡获得角色计数（新人訓練 06「支援で 6キャラクターゲット」实锤）
c63 = FakeConn({"currencies": {"1": [1000000, 0]}, "items": {},
                "item_slot_next": 1, "roles_owned": []})
H.h_gacha(c63, [[1], [1, 2, 1]], [], [], [[]])   # box1 十连
_cum = (c63.state.get("achv_cum") or {}).get("cum_gacha_roles") or 0
assert _cum >= 10, ("十连应记 ≥10 角色", _cum)
print("N4 OK：抽卡十连 → cum_gacha_roles=%s（9506 计数已接）" % _cum)

# N5 背包同步分包（深夜9②："上不去游戏了"）：3000 件不同道具 → 单包必超
#    16 位长度域 65535，客户端 HandleBackpackRply 靠"同 id 逐包 Append、
#    末包 flag=1"拼装——回包必须分包且能拼回原文
#    （深夜10 起石英同名并一条，改拿"大量不同道具"撑体积；迁移不会动它们）
c64 = FakeConn({"items": {}, "item_slot_next": 1, "currencies": {},
                "levels": {}})
st64 = c64.state["items"]
for i in range(3000):
    st64[str(200000 + i)] = {"a": 1, "slot": i + 1, "bp": 3}
full64 = IT.sync_json(c64)
assert len(full64) > 65535, ("测试前提：整包应超限", len(full64))
c64.pushes.clear()
c64.uint64s.clear()
H.h_backpack(c64, [[81], []], [[77]], [], [])
packs64 = [p for p in c64.pushes if p[1][0][0] == 82]
assert len(packs64) >= 2, ("应分包", len(packs64))
parts64 = [p[3][0][0] for p in packs64]
flags64 = [p[1][1][1] for p in packs64]
assert flags64[-1] == 1 and all(f == 0 for f in flags64[:-1]), flags64
assert "".join(parts64) == full64, "拼装后必须等于完整 JSON"
assert all(len(x) <= 50000 for x in parts64), [len(x) for x in parts64]
_u8264 = [u for u32, u in c64.uint64s if u32[0][0] == 82]
assert len(_u8264) == len(packs64) and all(u[0][0] == 77 for u in _u8264), _u8264
print("N5 OK：2100 份石英（JSON %s 字节）→ %s 包分包，末包 flag=1，可拼回"
      % (len(full64), len(packs64)))

# N6 批量 145 分包：700 条石英批量发放 → 每包 ≤300 条（≈37KB），分 3 包
c65 = FakeConn({"items": {}, "item_slot_next": 1, "currencies": {},
                "levels": {}})
made65 = []
for i in range(700):
    slot = i + 1
    key = str(308001) if i == 0 else "308001@%d" % slot
    rec = {"a": 1, "slot": slot, "bp": 8}
    c65.state["items"][key] = rec
    made65.append((308001, rec))
IT._push_change_multi(c65, made65)
p145 = [p for p in c65.pushes if p[1][0][0] == 145]
assert len(p145) == 3, ("700 条应分 3 包", len(p145))
for p in p145:
    assert len(p[3][0][0]) < 65535, len(p[3][0][0])
    body = json.loads(p[3][0][0])
    n = sum(len(v["sid"]) for v in body["backpack_type"].values())
    assert n <= 600, ("每包 ≤300 条 ×2 类型", n)
print("N6 OK：700 条批量 145 → 3 包（每包 ≤300 条）")

# N7 封包层护栏：超 65535 必须抛（丢一包可诊断），不许发出截断包毁全流
import titan as T7
try:
    T7.frame(T7.MSG_RPC, b"x" * 70000, T7.RC4(T7.KEY_S2C))
    raise AssertionError("超限帧应抛 ValueError")
except ValueError:
    pass
assert len(T7.frame(T7.MSG_RPC, b"x" * 100, T7.RC4(T7.KEY_S2C))) == 104
print("N7 OK：frame() 超限抛错、正常包完好（104 = 4 头 + 100 体）")

# N8 老档迁移（深夜10）：石英实例保留独立记录 + 装备中的不并 + 旧随身搬运倉庫
# 2026-11-02 ed49567034 幽灵槽：石英不再并回，否则客户端已看到的槽被删 → 272/274
# 报错 65。合并后仍由 count() 汇总数量。
c66 = FakeConn({
    "items": {
        "300003": {"a": 3, "slot": 10, "bp": 8},
        "300003@30": {"a": 2, "slot": 30, "bp": 8},
        "300004": {"a": 1, "slot": 20, "bp": 8},      # 槽 20 装备中（见下）
        "300004@31": {"a": 5, "slot": 31, "bp": 8},
        "75051": {"a": 2, "slot": 40, "bp": 2},       # 素材旧档在随身
    },
    "item_slot_next": 50,
    "orbments": {"role-local-201": {"slots": {"3": 20}}},
})
n66 = IT.migrate_bags(c66)
st66 = c66.state["items"]
assert int(st66["300003"]["a"]) == 3 and int(st66["300003@30"]["a"]) == 2, st66
assert IT.count(c66, 300003) == 5, st66
assert "300004@31" in st66 and "300004" in st66, ("装备中的不并", st66)
assert int(st66["300004"]["a"]) == 1, st66
assert st66["75051"]["bp"] == IT.bag_for_item(75051), st66["75051"]
n66b = IT.migrate_bags(c66)
assert n66b == 0, ("迁移应幂等（二跑零改动）", n66b)
print("N8 OK：石英槽 10/30 各自保留（合计 5）；装备中不并；素材搬倉庫；二跑零改动")

# N9 强化合并：已有同 new_iid 的未装备记录 → 合并进原槽那条（同名一条）
c67 = FakeConn({"items": {
    "308001": {"a": 5, "slot": 10, "bp": 8, "loc": 3},
    "308002": {"a": 2, "slot": 11, "bp": 8, "loc": 3},
}, "item_slot_next": 20, "currencies": {}, "levels": {}})
assert IT.replace_item(c67, 10, 308002, 308001)
assert IT.count(c67, 308001) == 4, c67.state["items"]     # 5-1 余量
assert IT.count(c67, 308002) == 3, c67.state["items"]     # 1 + 并入的 2
_k67, r67 = IT._rec_by_slot(c67, 10)
assert _k67 and IT._key_iid(_k67) == 308002 and int(r67["a"]) == 3, (_k67, r67)
assert len(IT._recs(c67, 308002)) == 1, ("合并后同名一条", IT._recs(c67, 308002))
print("N9 OK：强化拆一份 5→1+4；已有 308002×2 并入原槽 → 308002×3 一条")

# N10 获得进倉庫 / 探险中进リュック / 通关自动搬回
c68 = FakeConn({"items": {}, "item_slot_next": 1, "currencies": {},
                "levels": {}})
IT.grant(c68, 19997, 1)                      # 普通（AP 充能）
assert c68.state["items"]["19997"]["bp"] == 3, c68.state["items"]
c68.state["dungeon_instance"] = 50051        # 探险中
IT.grant(c68, 19997, 1)
assert any(IT._bp_of(r) == 2 for _k, r in IT._recs(c68, 19997)), \
    ("探险中获得 → 拆一条リュック份", c68.state["items"])
IT.grant(c68, 308001, 1)                     # 石英（探险中 → loc 2）
assert c68.state["items"]["308001"]["loc"] == 2, c68.state["items"]
n68 = IT.move_rucksack_to_storage(c68)
recs68 = IT._recs(c68, 19997)
assert len(recs68) == 1 and int(recs68[0][1]["a"]) == 2 \
    and IT._bp_of(recs68[0][1]) == 3, ("通关应并回倉庫一条", c68.state["items"])
assert c68.state["items"]["308001"]["loc"] == 3, c68.state["items"]
assert n68 == 2, n68
print("N10 OK：获得进倉庫；探险中进リュック；通关并回倉庫（%s 条）" % n68)

# N11 训练结算挂起+回城补发（④⑤）：after_battle 只挂起；面板 Sync 时完成
#     quest + 礼盒 + 关卡表奖励（战斗说明列的那份：米拉400+推荐状×4）
import training as T11
c69 = FakeConn({"quests": {}, "items": {}, "item_slot_next": 1,
                "currencies": {}, "levels": {}, "roles_owned": []})
c69.state["quickbattle"] = {"te": 1025, "quest": 41025, "trigger": 70021}
T11.after_battle(c69, 70021)
assert c69.state.get("qb_pending"), ("应挂起结算", sorted(c69.state.keys()))
assert "41025" not in (c69.state.get("quests") or {}), "战斗结束时不该已完成"
c69.pushes.clear()
T11.handle(c69, [[1], []], [[7]], [], [])
assert not c69.state.get("qb_pending"), "Sync 时应已结算"
assert Q.done(c69, 41025), ("回城结算应完成 quest", c69.state.get("quests"))
assert CUR.get(c69, 16) >= 700, ("米拉 400(关卡表)+300(礼盒)",
                                 CUR.get(c69, 16))
assert IT.count(c69, 1116) == 4, ("关卡表：みっしぃ推薦状×4",
                                  c69.state.get("items"))
assert CUR.get(c69, 35) == 40, ("礼盒：风耀晶片×40", c69.state.get("currencies"))
print("N11 OK：战斗结束只挂起；回城 Sync 结算（quest+礼盒+关卡表奖励）")

# N12 通关报告内容（⑦）：战利品 91/92/93 + 53/54/55 达成标记
c70 = FakeConn({"dungeon_section": 50051, "dungeon_instance": 50051,
                "dungeon_floor_idx": 0, "quests": {}, "items": {},
                "item_slot_next": 1, "currencies": {}})
CUR.grant(c70, 35, 5)
IT.grant(c70, 19997, 2)
_rank70, rj70, _gj70 = DU.result_payload(c70)
_d70 = json.loads(rj70)
assert _d70["91"].get("35") == 5, _d70["91"]
assert _d70["92"].get("19997") == 2, _d70["92"]
# 2026-10-17：不再恒达成——夹具没有 Boss 回合记录 → 53=[1,0]（未速杀）；
# 无续关/无战斗不能 → 54/55=[1,1]。
assert _d70["53"] == [1, 0] and _d70["54"] == [1, 1] \
    and _d70["55"] == [1, 1], _d70
print("N12 OK：报告战利品 91={35:5} 92={19997:2}，53 未达成/54/55 达成")

print()
print("============ O) 深夜11：BC买AP / AP药 / 邮件全删 / 女王链自愈 ============")

import conditions as C11
import energy as E11

# O1 BC 购买 AP（262）：价=progressive_price[times]、+100 封顶、补推 520 档位
assert H._ap_price(1) == 50 and H._ap_price(2) == 150 \
    and H._ap_price(12) == 800 and H._ap_price(13) == 800, \
    (H._ap_price(1), H._ap_price(2), H._ap_price(12), H._ap_price(13))
c71 = FakeConn({"energies": {"1": 86}, "energy_cap": 111,
                "currencies": {"1": [100000, 0]}})
bc0 = CUR.get(c71, 1)
H.h_shop(c71, [[262], []], [], [], [])
sh71 = [(u, s) for m, u, _s, s in c71.pushes if m == R.C_SHOP]
assert sh71[-2][0][0] == [518] and sh71[-1][0][0] == [520], sh71
assert sh71[-1][0][1] == [2], ("买后应补推 520[档位2]", sh71[-1])
assert CUR.get(c71, 1) == bc0 - 50, CUR.get(c71, 1)
assert c71.state["buy_ap_times"] == 2, c71.state.get("buy_ap_times")
assert E11.get(c71, E11.ACTION) == 111, E11.get(c71, E11.ACTION)  # 86+100 封顶
_en71 = [(u, s) for m, u, _s, s in c71.pushes if m == R.C_ENERGY]
assert _en71 and '"energy":111' in _en71[-1][1][0][0], _en71[-1:]
H.h_shop(c71, [[264], []], [], [], [])
assert c71.pushes[-1][1] == [[520], [2]], c71.pushes[-1]
print("O1 OK：262 -> 518+520[2]，BC-50；AP 86->111（封顶）；264 回档位 2")

# O2 第二次购买按第二档 150；BC 不足 -> Error(65535,7) 不扣不加
H.h_shop(c71, [[262], []], [], [], [])
assert CUR.get(c71, 1) == bc0 - 200, CUR.get(c71, 1)
c71.state["currencies"]["1"] = [10, 0]
H.h_shop(c71, [[262], []], [], [], [])
assert c71.pushes[-1][1] == [[65535], [7]], c71.pushes[-1]
assert CUR.get(c71, 1) == 10
print("O2 OK：第二档价 150；BC 不足 -> Error(65535,7)")

# O3 AP 药（263）：19995×2 -> +10；无货 -> Error(7)
c72 = FakeConn({"energies": {"1": 86}, "energy_cap": 111, "items": {},
                "item_slot_next": 5, "currencies": {}})
IT.grant(c72, 19995, 2)
H.h_shop(c72, [[263], [19995, 2]], [], [], [])
assert c72.pushes[-1][0] == R.C_SHOP and c72.pushes[-1][1] == [[519], []], \
    c72.pushes[-1]
assert E11.get(c72, E11.ACTION) == 96, E11.get(c72, E11.ACTION)
assert IT.count(c72, 19995) == 0, c72.state.get("items")
H.h_shop(c72, [[263], [19996, 1]], [], [], [])
assert c72.pushes[-1][1] == [[65535], [7]], c72.pushes[-1]
print("O3 OK：263 -> 519，AP 86->96，扣 19995×2；无货 -> Error(7)")

# O4 邮件全部删除（11）：回包 = 被删 uid 的 JSON 数组（客户端按列表移除）
c73 = FakeConn({"mails": [{"uid": "m-u1", "read": False},
                          {"uid": "m-u2", "read": True}]})
H.h_mail(c73, [[11]], [[7]], [], [])
m73, u73, _s73, s73 = c73.pushes[-1]
assert m73 == R.C_MAIL and u73[0][0] == 12, c73.pushes[-1]
assert json.loads(s73[0][0]) == ["m-u1", "m-u2"], s73[0][0]
assert c73.state["mails"] == []
print("O4 OK：全部删除回 uid 列表 %s（之前回 [] = 没反应）" % s73[0][0])

# O5 女王链自愈：201 完成 + 9016 缺 -> 9016 补完成、252 变可接
_save74 = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      "save_state.json"), encoding="utf-8"))
c74 = FakeConn(copy.deepcopy(_save74))
_qs74 = c74.state.setdefault("quests", {})
_qs74["201"] = {"id": 201, "status": 4, "completed_step": 6,
                "pending_step": 0, "pending_step_data": {}}
_qs74.pop("9016", None)
_qs74.pop("252", None)
c74.state["player_lv"] = 12
assert not Q.done(c74, 9016)
assert not C11.can_start(c74, 252), "前置确认：9016 缺 -> 252 不可接"
out74 = Q.visible_quests(c74)
assert Q.done(c74, 9016), ("9016 应被自愈完成", out74.get("9016"))
assert C11.can_start(c74, 252), "9016 完成后 252 应可接"
assert out74.get("252", {}).get("status") == 2, \
    ("252 应下发为 Startable", out74.get("252"))
print("O5 OK：201 完成 -> 9016 自愈（status4）-> 252 可接（status2）")

print()
print("ALL OK")
