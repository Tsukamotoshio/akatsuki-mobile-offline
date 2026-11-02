# -*- coding: utf-8 -*-
"""③⁸² 星石属性（官方 rank 表）回归。

覆盖：
  A1 官方 Base B/A 表（rank1/6/7 关键值）；
  A2 副属性 A 表（地/水/火/風/時/空/幻）；
  A3 rank 判定（_levelGroup 2006→6、2003→3）；
  A4 rank6 暗之石/雪之石 = 2 条（基础 + 追加），数值在官方表内；
  A5 rank3 雪之石 = 1 条；
  A6 旧版 attr_list（无 attr_ver）登录 heal 重生成且幂等；
  A7 星盘有效槽：组1 不含槽2/7；组4 含槽2；属性合计只算有效槽。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q
import starstone as SS

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# A1 官方表
assert SS._RANK_BASE[1][1] == 50 and SS._RANK_A[1][1] == 100
assert SS._RANK_BASE[1][7] == 15 and SS._RANK_A[1][7] == 30
assert SS._RANK_BASE[6][1] == 300 and SS._RANK_A[6][1] == 350
assert SS._RANK_BASE[6][7] == 90 and SS._RANK_A[6][7] == 105
assert SS._RANK_BASE[7][1] == 500 and SS._RANK_A[7][1] == 600
assert SS._RANK_BASE[7][8] == 50 and SS._RANK_A[7][8] == 60
print("A1 OK：官方 rank 表")

# A2 副属性 A 表
assert SS._A_STATS[1] == (1, 7)      # 地 HP/DEF
assert SS._A_STATS[2] == (1, 9)      # 水 HP/ADF
assert SS._A_STATS[3] == (6, 7)      # 火 STR/DEF
assert SS._A_STATS[4] == (9, 3)      # 風 ADF/EP
assert SS._A_STATS[5] == (8, 6)      # 時 ATS/STR
assert SS._A_STATS[6] == (9, 7)      # 空 ADF/DEF
assert SS._A_STATS[7] == (8, 3)      # 幻 ATS/EP
print("A2 OK：副属性 A 表")

# A3 rank 判定
assert SS._rank_of(315066, {"element_sum_tbl": {}}) == 6
assert SS._rank_of(315063, {"element_sum_tbl": {}}) == 3
assert SS._rank_of(320116, {"element_sum_tbl": {}}) == 6
print("A3 OK：rank 判定")

# A4 rank6：暗之石6（時副属性）/ 雪之石6（幻副属性）
_ALLOWED_B = {}
_ALLOWED_A = {}
for r in range(1, 8):
    for st, v in SS._RANK_BASE[r].items():
        _ALLOWED_B.setdefault(st, set()).add(v)
    for st, v in SS._RANK_A[r].items():
        _ALLOWED_A.setdefault(st, set()).add(v)
_EXTRA = {5, 15, 50}
for iid, el in ((320116, {"5": 2, "7": 4}), (315066, {"2": 5, "7": 1})):
    ss = {"item_id": iid, "item_sid": 9000 + (iid % 1000),
          "star_stone_uid": "item-%d" % (9000 + (iid % 1000)),
          "element_sum_tbl": el}
    attrs = [a for a in SS.gen_attr_list(iid, ss).values()]
    assert len(attrs) == 2, (iid, attrs)
    basic, extra = attrs
    st, val = int(basic["id"]), int(basic["value"])
    assert val in _ALLOWED_B.get(st, set()) | _ALLOWED_A.get(st, set()), \
        (iid, attrs)
    assert int(extra["id"]) in SS._ATTR_IDS and int(extra["value"]) in _EXTRA, \
        (iid, attrs)
    print("A4 OK：%s 2 条 %s" % (iid, attrs))

# A5 rank3：雪之石3 = 1 条
ss3 = {"item_id": 315063, "item_sid": 9003,
       "star_stone_uid": "item-9003", "element_sum_tbl": {"2": 2, "7": 1}}
attrs3 = list(SS.gen_attr_list(315063, ss3).values())
assert len(attrs3) == 1, attrs3
st3, v3 = int(attrs3[0]["id"]), int(attrs3[0]["value"])
assert v3 in _ALLOWED_B.get(st3, set()) | _ALLOWED_A.get(st3, set()), attrs3
print("A5 OK：315063 1 条 %s" % attrs3)

# A6 heal 旧数据 + 幂等
import items as IT  # noqa: E402
c = FakeConn({"items": {}, "item_slot_next": 1, "roles_owned": []})
IT.grant(c, 315063, 1)
slot, iid, rec, ss = SS.iter_stones(c)[0]
ss.pop("attr_ver", None)
ss["attr_list"] = {"0": {"id": 1, "value_type": 1, "value": 100}}
n = SS.heal_attrs(c)
assert n == 1, n
assert ss.get("attr_ver") == SS.ATTR_VER, ss
assert len(ss["attr_list"]) == 1 and \
    list(ss["attr_list"].values())[0]["value"] != 100, ss["attr_list"]
before = len(c.pushes)
assert SS.heal_attrs(c) == 0
assert len(c.pushes) == before, "attr_ver=2 不应重复推送"
print("A6 OK：旧数据重生成且幂等")

# A7 attr_sum = 所有已镶嵌星石（与 LINE 无关）；有效槽只影响七元素
c2 = FakeConn({"items": {}, "item_slot_next": 1, "roles_owned": [62112],
               "star_plates": {}})
IT.grant(c2, 314044, 1)       # 土之石4（地/時）
IT.grant(c2, 315063, 1)       # 雪之石3（水/幻）
stones = SS.iter_stones(c2)
uid_a = stones[0][3]["star_stone_uid"]
uid_b = stones[1][3]["star_stone_uid"]
c2.state["star_plates"]["role-local-62112"] = {
    "role_group_id": 6601,
    "choose_slot_skill_group_id": 1,
    "star_stone_list": {"2": uid_a, "12": uid_b},
    "open_slot_skill_group_list": {"1": 1},
    "attr_sum_list": {},
}
act1 = SS._active_sockets(6601, 1)
act4 = SS._active_sockets(6601, 4)
assert 7 not in act1 and 2 not in act1 and 12 in act1, act1
assert 2 in act4 and 7 not in act4, act4
expected = {}
for _s, _iid, _rec, _ss in stones:
    for _a in (_ss.get("attr_list") or {}).values():
        _id = int(_a["id"])
        expected[_id] = expected.get(_id, 0) + int(_a["value"])
SS.recalc_attr_sum(c2, "role-local-62112")
e = c2.state["star_plates"]["role-local-62112"]
got1 = {int(a["id"]): int(a["value"]) for a in e["attr_sum_list"].values()}
assert got1 == expected, (got1, expected)
e["choose_slot_skill_group_id"] = 4
SS.recalc_attr_sum(c2, "role-local-62112")
got4 = {int(a["id"]): int(a["value"]) for a in e["attr_sum_list"].values()}
assert got4 == expected, (got4, expected)
print("A7 OK：attr_sum 计入所有槽（槽2+槽12）；LINE 有效槽只影响七元素")

print("ALL OK")
