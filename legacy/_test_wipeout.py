# -*- coding: utf-8 -*-
"""扫讨（扫荡券）自测（⑮⁵ 2026-10-15）。

用户报："身上有扫荡券扫荡不了刚通关的东柏斯街道"。根因=列表 Score("11")
恒空 → `_wipeOutBtn.isEnabled = section.Score == "S"` 恒 false（与"评价是
空的"同根因）。修复：已通关（dgn_cleared）发 "11":"S" + 实装 cmd 25 ->
281（GiftBoxResultInfo 报告；券-1 / AP 扣 / クリアボーナス入账）。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU
import energy as E
import items as IT
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _wipe_pushes(c):
    return [s32 for _, _, s32, _ in c.pushes
            if s32 and s32[0] and s32[0][0] == DU.C_WIPE_OUT]


def _wipe_str(c):
    strs = [s for _, _, s32, strs in c.pushes
            if s32 and s32[0] and s32[0][0] == DU.C_WIPE_OUT
            for row in strs for s in row]
    return strs[-1] if strs else None


# ---- 0) explore_clear_bonus 数据核 ----------------------------------------
pt, gj, res, rid = DU.explore_clear_bonus(5001)
assert pt == 1 and rid == 5001 and res and res["currency"], (pt, gj, rid)
pt2, gj2, res2, rid2 = DU.explore_clear_bonus(3203)     # 米拉：无翻牌行
assert (pt2, gj2, res2) == (0, "", None) and rid2 == 3203, (pt2, gj2, res2)
pt3, _, res3, rid3 = DU.explore_clear_bonus(50051)      # 无 section 行
assert (pt3, res3, rid3) == (0, None, 0), (pt3, res3, rid3)
pt4, gj4, res4, rid4 = DU.explore_clear_bonus(5031)
assert pt4 == 1 and rid4 == 5031 and res4["currency"], (pt4, gj4, rid4)
print("§0 OK：5001/5031 有翻牌礼包，3203（米拉）/50051 无；gift=%s" % gj4[:90])

BASE = {
    "dgn_cleared": [5001],
    # lv30：1350 经验不升级（need_xp(30)=34500）——否则升级会触发
    # raise_cap_and_fill 把 AP 全回满，干扰"AP-15"断言（首跑踩过）。
    "player_lv": 30, "player_xp": 0,
    "items": {"99": {"a": 2, "slot": 1, "bp": 3},
              "97": {"a": 1, "slot": 2, "bp": 3}},
    "currencies": {}, "quests": {},
}

# ---- 1) 成功扫讨：cmd25 [inst, sec, ticket] -> 281 报告 + 券-1 + AP扣 -------
c = FakeConn(copy.deepcopy(BASE))
ap0 = E.get(c, 1)
DU.handler(c, [[25], [25, 5001, 99]], [[]])
wp = _wipe_pushes(c)
assert wp, "应推 281"
body = json.loads(_wipe_str(c))
assert set(body.keys()) == {"currency", "item", "role"}, body
assert body["currency"], ("报告应有耀晶片", body)
assert body["item"], ("报告应有道具掉落（③⁶⁰ 用户裁定版）", body)
assert IT.count(c, 99) == 1, ("券应 -1", IT.count(c, 99))
assert IT.count(c, 97) == 1, ("另一种券不该动", IT.count(c, 97))
assert E.get(c, 1) == ap0 - 15, ("AP 应扣 section._ap_ticket=15",
                                 (ap0, E.get(c, 1)))
print("§1 OK：281 报告 currency=%s；券 99 2->1；AP %s->%s"
      % (body["currency"], ap0, E.get(c, 1)))

# ---- 2) 未通关的 section -> 拒绝（空报告、券不动） --------------------------
c2 = FakeConn(copy.deepcopy(BASE))
c2.state["dgn_cleared"] = []
ap_before2 = E.get(c2, 1)
DU.handler(c2, [[25], [25, 5002, 99]], [[]])
assert json.loads(_wipe_str(c2)) == {"currency": {}, "item": {}, "role": {}}
assert IT.count(c2, 99) == 2, ("券不该动", IT.count(c2, 99))
assert E.get(c2, 1) == ap_before2, ("AP 不该动", E.get(c2, 1))
print("§2 OK：未通关拒绝（空报告，券/AP 不动）")

# ---- 3) 券种不在 section 列表 -> 拒绝 --------------------------------------
c3 = FakeConn(copy.deepcopy(BASE))
c3.state["items"]["98"] = {"a": 5, "slot": 3, "bp": 3}
DU.handler(c3, [[25], [25, 5001, 98]], [[]])
assert json.loads(_wipe_str(c3)) == {"currency": {}, "item": {}, "role": {}}
assert IT.count(c3, 98) == 5, ("外来券不该被扣", IT.count(c3, 98))
print("§3 OK：券种校验（98 不在 [99,97]）拒绝")

# ---- 4) 背包没有券 -> 拒绝 -------------------------------------------------
c4 = FakeConn(copy.deepcopy(BASE))
c4.state["items"] = {}
DU.handler(c4, [[25], [25, 5001, 99]], [[]])
assert json.loads(_wipe_str(c4)) == {"currency": {}, "item": {}, "role": {}}
print("§4 OK：无券拒绝")

# ---- 5) 券 97 也可用（section 列表 [99,97]） -------------------------------
c5 = FakeConn(copy.deepcopy(BASE))
DU.handler(c5, [[25], [25, 5001, 97]], [[]])
assert IT.count(c5, 97) == 0, IT.count(c5, 97)
assert json.loads(_wipe_str(c5))["currency"], "97 券也应成功"
print("§5 OK：券 97 可用")

# ---- 6) ③⁶⁰ 自动探索道具掉落：木石系全随机×15 + 20%饰品/40%石英 --------------
# 2026-10-15 用户裁定：基础池 = cls8＝破片/欠片/キューブのみ（食材不抽）。
c6 = FakeConn(copy.deepcopy(BASE))
DU.handler(c6, [[25], [25, 5001, 97]], [[]])
body6 = json.loads(_wipe_str(c6))
it6 = {int(k): int(v) for k, v in body6["item"].items()}
total6 = sum(it6.values())
assert 15 <= total6 <= 17, ("基础 15 个 + 至多 2 个附加（饰品/石英）", it6)
cat6 = DU._item_cat()
assert all(cat6.get(i, ("", 0))[1] in (4, 6, 7, 8, 15) for i in it6), it6
n8 = sum(n for i, n in it6.items() if cat6.get(i, ("", 0))[1] == 8)
assert n8 == 15, ("基础 15 个应全部为 cls8 木石系", it6)
print("§6 OK：97 券掉落 %d 个（木石系 15 + 附加 %d）（%s …）"
      % (total6, total6 - 15, list(it6.items())[:5]))

print()
print("ALL OK")
