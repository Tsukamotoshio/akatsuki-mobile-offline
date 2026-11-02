# -*- coding: utf-8 -*-
"""GM「清空仓库道具」回归：只清仓库页，保留任务/リュック/穿戴/镶嵌。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H          # noqa: E402
import items as IT           # noqa: E402
import rpc_ids as R          # noqa: E402

IT._persist = lambda conn: None
IT._log = lambda msg: None
H.backpack_info_json = lambda conn: "[]"


class FakeConn:
    def __init__(self):
        self.state = {"items": {}, "item_slot_next": 20}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def make():
    c = FakeConn()
    c.state["items"] = {
        # 任务道具(1) / リュック(2)：保留
        "2": {"a": 1, "slot": 1, "bp": 1},
        "3": {"a": 1, "slot": 2, "bp": 2},
        # 仓库普通页(3)：删除
        "4": {"a": 9, "slot": 3, "bp": 3},
        "4@14": {"a": 1, "slot": 14, "bp": 3},
        # 装备仓库页(4)：饰品/武器/防具删除
        "65002": {"a": 1, "slot": 4, "bp": 4},
        "400000": {"a": 1, "slot": 11, "bp": 4},
        "500000": {"a": 1, "slot": 12, "bp": 4},
        # 石英(8)：仓库份删除；已装备/リュック份保留
        "300001": {"a": 2, "slot": 5, "bp": 8, "loc": 3},
        "300002": {"a": 1, "slot": 6, "bp": 8, "loc": 3},
        "300003": {"a": 1, "slot": 7, "bp": 8, "loc": 2},
        # 未鉴定(6) / 灵魂(9) / 星石(16)
        "201": {"a": 1, "slot": 13, "bp": 6},
        "80": {"a": 1, "slot": 8, "bp": 9},
        "314001": {"a": 1, "slot": 9, "bp": 16,
                   "attr": {"star_stone": {"star_stone_uid": "item-9"}}},
        "314002": {"a": 1, "slot": 10, "bp": 16,
                   "attr": {"star_stone": {"star_stone_uid": "item-10"}}},
    }
    # 已装备核心回路：槽 6 的 300002
    c.state["orbments"] = {"role-local-62112": {"master_sid": 6}}
    # 已镶嵌星石：槽 10 的 314002
    c.state["star_plates"] = {
        "role-local-62112": {"star_stone_list": {"1": "item-10"}}}
    return c


c = make()
removed, left, stones = IT.clear_warehouse(c)
assert removed == 9, removed
assert left == 5, left
assert stones == 1, stones
assert set(c.state["items"]) == {"2", "3", "300002", "300003", "314002"}, \
    c.state["items"]
print("C1 OK：删除 9 条；任务/リュック/已装备石英/已镶嵌星石保留")

# 145 删除信号：每个被删槽位都有 item id=0；保留槽位不在删除包里
bp145 = [p for p in c.pushes if p[0] == R.C_BACKPACK
         and p[1] and p[1][0][0] == 145]
assert bp145, "应有 145 删除推送"
payload = json.loads(bp145[-1][4][0][0])
deleted = set()
for t, d in payload["backpack_type"].items():
    for slot, item in (d.get("sid") or {}).items():
        assert int(item["iid"]) == 0, (t, slot, item)
        deleted.add(int(slot))
assert deleted == {3, 4, 5, 8, 9, 11, 12, 13, 14}, deleted
assert not ({1, 2, 6, 7, 10} & deleted), deleted
print("C2 OK：145 删除信号覆盖 9 个仓库槽，保留槽无信号")

# 星石注册表移除：只移除未镶嵌的 item-9
st = [p for p in c.pushes if p[0] == R.C_STAR_STONE]
assert len(st) == 1, st
assert st[0][1] == [[2], []], st[0]
assert st[0][4] == [["item-9"]], st[0][4]
print("C3 OK：C_STAR_STONE cmd2 只移除 item-9")

# 幂等：第二次没有可删项
r2, l2, s2 = IT.clear_warehouse(c)
assert (r2, l2, s2) == (0, 5, 0), (r2, l2, s2)
print("C4 OK：重复执行不再删除")

# class 1 任务道具即使被旧数据放在仓库页也保留
c2 = make()
c2.state["items"]["2"] = {"a": 1, "slot": 1, "bp": 3}
IT.clear_warehouse(c2)
assert "2" in c2.state["items"], c2.state["items"]
print("C5 OK：class1 任务道具不被仓库清理删除")

# loc=2（リュック展示）的星石也保留
c3 = make()
c3.state["items"]["314003"] = {
    "a": 1, "slot": 15, "bp": 16, "loc": 2,
    "attr": {"star_stone": {"star_stone_uid": "item-15"}}}
IT.clear_warehouse(c3)
assert "314003" in c3.state["items"], c3.state["items"]
print("C6 OK：loc=2 的星石保留")

print("ALL CLEAR-WAREHOUSE TESTS OK")
