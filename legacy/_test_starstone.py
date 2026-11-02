# -*- coding: utf-8 -*-
"""③⁸¹ 星石（メディカルクォーツ）自测。

S1 鉴定 ★6 メディカルクオーツBOX（412）：随机 1 颗（不是空、也不是 13 颗）
S2 鉴定 ★6 地属性箱（413）：随机 1 颗地属性星石
S3 发放 class16 → 独立实例 + attr.star_stone + C_STAR_STONE 推送
S4 镶嵌 → 星盘 star_stone_list + insert_plate_role_uid + 双推送
S5 取下 → 恢复空闲
S6 同 insertGroup 冲突拒绝
S7 强化 → 牺牲删除、目标经验/等级、花费扣除、C_STAR_STONE 更新
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D          # noqa: E402
import items as IT          # noqa: E402
import rewards as RW        # noqa: E402
import starstone as SS      # noqa: E402
import starplate as SP      # noqa: E402
import currency as C        # noqa: E402
import rpc_ids as R         # noqa: E402

IT._persist = lambda conn: None
SP_SAVE = []


class FakeConn:
    def __init__(self):
        self.state = {"items": {}, "item_slot_next": 1, "currencies": {}}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def pushes_of(c, module):
    return [p for p in c.pushes if p[0] == module]


# ---- S1/S2 鉴定星石箱 -------------------------------------------------------
for _ in range(50):
    res = RW.identify_container(412)          # ★6 メディカルクオーツBOX
    assert res and len(res["items"]) == 1, res
    iid = int(next(iter(res["items"])))
    assert SS.is_stone(iid), ("S1 应为星石", iid)
print("S1 OK：★6 通用箱 -> 随机 1 颗星石（50 次均为 1 颗）")

for _ in range(50):
    res = RW.identify_container(413)          # ★6 地属性箱
    assert res and len(res["items"]) == 1, res
    iid = int(next(iter(res["items"])))
    assert 314006 <= iid <= 314126, iid
print("S2 OK：★6 地属性箱 -> 随机 1 颗地属性星石")

# 非星石箱走原逻辑（原木碎片 75153 全条目）
res = RW.identify_container(75153)
assert res is None or len(res["items"]) >= 1
print("S2b OK：普通容器鉴定路径未受影响")

# ---- S3 发放 ---------------------------------------------------------------
c = FakeConn()
n = IT.grant(c, 314006, 2)
assert n == 2, n
stones = SS.iter_stones(c)
assert len(stones) == 2, stones
for slot, iid, rec, ss in stones:
    assert iid == 314006 and rec["bp"] == 16 and rec["a"] == 1
    assert ss["star_stone_uid"] == "item-%s" % slot
    assert ss["stone_design_id"] == 1006
    assert ss["level_tbl"]["id"] == 2006 and ss["level_tbl"]["lv"] == 0
    assert ss["element_sum_tbl"] == {"1": 6}, ss["element_sum_tbl"]
    assert ss["insert_plate_role_uid"] == ""
assert len({s[0] for s in stones}) == 2, "槽必须各不相同"
pushes = pushes_of(c, R.C_STAR_STONE)
assert len(pushes) == 2, pushes
assert pushes[0][1] == [[1], []], pushes[0]
assert json.loads(pushes[0][4][0][1])["item_id"] == 314006
print("S3 OK：星石独立实例 + attr.star_stone + C_STAR_STONE cmd1")

# sync_json 里 attr 要带上（登录完整同步注册用）
c2 = FakeConn()
IT.grant(c2, 314006, 1)
body = json.loads(IT.sync_json(c2))
slot0 = next(iter(body["backpack_type"]["16"]["sid"]))
item0 = body["backpack_type"]["16"]["sid"][slot0]
assert item0["attr"]["star_stone"]["stone_design_id"] == 1006, item0
print("S3b OK：完整背包同步含 attr.star_stone")

# ---- S4/S5 镶嵌 / 取下 ------------------------------------------------------
c = FakeConn()
IT.grant(c, 314006, 1)
slot, iid, rec, ss = SS.iter_stones(c)[0]
uid = ss["star_stone_uid"]
role_uid = "role-local-201"
SS.do_insert(c, 201, 4, role_uid, uid)      # socket 4 = 元素 1（地）可与地石
# 201 的组 0 不存在于设计表 -> 槽元素校验返回 0（任意槽）
e = SP.entry_of(c, role_uid)
assert e["star_stone_list"].get("4") == uid, e
assert ss["insert_plate_role_uid"] == role_uid, ss
sp = pushes_of(c, R.C_STAR_PLATE)
assert sp and json.loads(sp[-1][4][0][1])["star_stone_list"]["4"] == uid
st = pushes_of(c, R.C_STAR_STONE)
assert st[-1][1][0][0] == 1, st[-1]
print("S4 OK：镶嵌 -> 星盘槽 + 星石 insert_plate_role_uid + 双推送")

SS.do_takeout(c, 4, uid)
assert ss["insert_plate_role_uid"] == "", ss
assert "4" not in (SP.entry_of(c, role_uid)["star_stone_list"]), e
print("S5 OK：取下 -> 星石恢复空闲 + 星盘槽清空")

# ---- S6 同组冲突 -----------------------------------------------------------
# 2026-10-20 用户确认：同一种星石全盘只能插 1 颗（原版规则），保持拦截。
c = FakeConn()
IT.grant(c, 314006, 2)
s0, s1 = SS.iter_stones(c)
SS.do_insert(c, 201, 1, "role-local-201", s0[3]["star_stone_uid"])
SS.do_insert(c, 201, 2, "role-local-201", s1[3]["star_stone_uid"])
e = SP.entry_of(c, "role-local-201")
assert list(e["star_stone_list"].keys()) == ["1"], e
assert s1[3]["insert_plate_role_uid"] == ""
print("S6 OK：同 insertGroup 第二颗被拒绝")

# ---- S7 强化（目标=已镶嵌，客户端实际路径） --------------------------------
c = FakeConn()
C.set_value(c, 16, 10 ** 9)
C.set_value(c, 32, 10 ** 9)
IT.grant(c, 314001, 3)        # 目标 + 2 颗牺牲（expGroup 101 / lv0 = 275）
stones = SS.iter_stones(c)
target = stones[0][3]["star_stone_uid"]
sacs = [s[3]["star_stone_uid"] for s in stones[1:]]
# 客户端强化按钮在星盘槽的星石列表上 → 目标是已镶嵌的星石
SS.do_insert(c, 201, 1, "role-local-201", target)
assert SS.by_uid(c, target)[3]["insert_plate_role_uid"] == "role-local-201"
before_mira = C.get(c, 16)
SS.do_strengthen(c, sacs + [target])
assert len(SS.iter_stones(c)) == 1, SS.iter_stones(c)
left = SS.iter_stones(c)[0][3]
# 275*2=550 exp，lv0 cap 500 → Lv1，余 50
assert left["level_tbl"]["lv"] == 1 and left["level_tbl"]["xp"] == 50, left["level_tbl"]
assert left["insert_plate_role_uid"] == "role-local-201", left
assert SP.entry_of(c, "role-local-201")["star_stone_list"].get("1") == target
assert C.get(c, 16) < before_mira, "强化应扣米拉"
rm = pushes_of(c, R.C_STAR_STONE)
assert sum(1 for p in rm if p[1][0][0] == 2) == 2, "两次 removeStarStoneData"
assert rm[-1][1][0][0] == 1, "最后一次是目标更新"
print("S7 OK：强化已镶嵌目标 + 消耗 2 颗 + Lv1/50xp + 扣费 + 推送")

print("ALL OK")
