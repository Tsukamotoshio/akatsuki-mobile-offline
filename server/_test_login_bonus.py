# -*- coding: utf-8 -*-
"""登录奖励（③⁸⁴）自测：SyncRply 组数据 / cmd17 领奖 / 跨日推进 / 月循环。

背景：2026-10-21 用户"登录ボックス点了没反应"——旧 SyncRply group_data=[]
→ 客户端 GetNextValidMethodIndex = -1 → ClosePanel()。现在必须下发
prefab _displayMethods ∩ design 表的组 2 / 8。
"""
import io
import json
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
sys.path.insert(0, ".")
import handlers as H
import login_bonus as LB
import quests as Q
import rewards as RW


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# 使用固定设计数据，测试无需依赖本地导出的运行文件。
LB._DATA = {"groups": {
    "2": {"final_day": 3304, "days": {
        "1": {"mail": 10001, "gift": 100001},
        "2": {"mail": 10002, "gift": 100002},
    }},
    "8": {"final_day": 28, "days": {
        "1": {"mail": 20001, "gift": 200114},
        "2": {"mail": 20002, "gift": 200115},
    }},
}}

# 测试期间不写真实存档、不真的发奖
Q.persist = lambda conn: None
grants = []
RW.resolve_group = lambda gid: {"currency": {}, "items": {int(gid): 1},
                                "roles": {}}
RW.grant_result = lambda conn, res, tag="": grants.append((res, tag))

BASE = LB._cycle_index()
c = FakeConn()

# L1：首次 Sync → 组 2/8 都下发，day=1、checked=0、active=1
H.h_login_bonus(c, [[1], []], [[42]], [], [])
mod, u32, u64, s32, strings = c.pushes[-1]
assert u32 == [[2], [0]], u32
assert u64 == [[42]], u64
d = json.loads(strings[0][0])
assert d["active"] == 1 and d["l_checked"] == 0, d
by = {g["group"]: g for g in d["group_data"]}
assert set(by) == {2, 8}, by
for gid in (2, 8):
    g = by[gid]
    assert g["day_count"] == 1, g
    assert g["reward_day"] == 1, g
    assert g["checked"] == 0, g
    assert g["count_per_page"] == 28, g
    assert g["duration_e"] > g["duration_s"], g
assert by[2]["cycle"] == 0 and by[8]["cycle"] == 1, by
assert 0 < d["second"] <= 86400, d
print("L1 OK：SyncRply 下发组 2/8（day=1, checked=0, cycle 正确）")

# L2：cmd17 组 2 → 回 18 [0,2]，发当天 giftbox（gift 100001），标记已领
H.h_login_bonus(c, [[17], [2]], [[42]], [], [])
mod, u32, u64, s32, strings = c.pushes[-1]
assert u32 == [[18], [0, 2]], u32
assert u64 == [[42]], u64
assert strings == [[""]], strings
assert len(grants) == 1 and grants[0][0]["items"] == {100001: 1}, grants
assert "登录奖励" in grants[0][1], grants
st = c.state["login_bonus"]
assert st["groups"]["2"]["checked"] == 1, st
print("L2 OK：cmd17 回 18[0,2] + 发放 gift 100001 + checked=1")

# L3：同日重复 cmd17 → 不重复发奖
H.h_login_bonus(c, [[17], [2]], [[42]], [], [])
assert len(grants) == 1, grants
print("L3 OK：同日重复领奖不重复发放")

# L4：跨日 → day+1、checked 保留旧值（=未领），可领第 2 天（gift 100002）
LB._cycle_index = lambda: BASE + 1
H.h_login_bonus(c, [[1], []], [[42]], [], [])
d = json.loads(c.pushes[-1][4][0][0])
by = {g["group"]: g for g in d["group_data"]}
assert by[2]["day_count"] == 2 and by[2]["checked"] == 0, by
assert by[8]["day_count"] == 2 and by[8]["checked"] == 0, by
H.h_login_bonus(c, [[17], [8]], [[42]], [], [])
assert len(grants) == 2 and grants[1][0]["items"] == {200115: 1}, grants
assert c.state["login_bonus"]["groups"]["8"]["checked"] == 2, c.state
print("L4 OK：跨日 day=2 + 组 8 第 2 天 gift 200115")

# L5：组 8 第 28 天 → 次日循环回第 1 天并重新可领
LB._cycle_index = lambda: BASE + 2
st = c.state["login_bonus"]
st["cycle"] = BASE + 1
st["groups"]["8"] = {"day": 28, "checked": 28}
H.h_login_bonus(c, [[1], []], [[42]], [], [])
d = json.loads(c.pushes[-1][4][0][0])
by = {g["group"]: g for g in d["group_data"]}
assert by[8]["day_count"] == 1 and by[8]["checked"] == 0, by
print("L5 OK：组 8 月末循环回第 1 天（checked 归零）")

# L6：组 2 封顶不越界（3304）
st["cycle"] = BASE + 1
st["groups"]["2"] = {"day": 3304, "checked": 3303}
LB._cycle_index = lambda: BASE + 2
H.h_login_bonus(c, [[1], []], [[42]], [], [])
d = json.loads(c.pushes[-1][4][0][0])
by = {g["group"]: g for g in d["group_data"]}
assert by[2]["day_count"] == 3304, by
print("L6 OK：组 2 累计天数封顶 3304")

# L7：礼盒发放异常 → 回错误，不标记已领取，允许重试
def fail_grant(conn, res, tag=""):
    raise RuntimeError("simulated reward failure")


RW.grant_result = fail_grant
failed = FakeConn({"login_bonus": {
    "cycle": BASE + 2,
    "groups": {"2": {"day": 1, "checked": 0}},
}})
H.h_login_bonus(failed, [[17], [2]], [[42]], [], [])
assert failed.pushes[-1][1] == [[18], [1, 2]], failed.pushes[-1]
assert failed.state["login_bonus"]["groups"]["2"]["checked"] == 0, failed.state
RW.grant_result = lambda conn, res, tag="": grants.append((res, tag))
ok, day = LB.handle_checked(failed, 2)
assert ok and day == 1, (ok, day)
assert failed.state["login_bonus"]["groups"]["2"]["checked"] == 1, failed.state
print("L7 OK：发奖失败保留未领取状态，重试成功后才标记")

# L8：礼盒解析出空奖励 → 回错误、不标记已领；修复数据后可重试
RW.resolve_group = lambda gid: {"currency": {}, "items": {}, "roles": {}}
empty = FakeConn({"login_bonus": {
    "cycle": BASE + 2,
    "groups": {"2": {"day": 1, "checked": 0}},
}})
H.h_login_bonus(empty, [[17], [2]], [[42]], [], [])
assert empty.pushes[-1][1] == [[18], [1, 2]], empty.pushes[-1]
assert empty.state["login_bonus"]["groups"]["2"]["checked"] == 0, empty.state
RW.resolve_group = lambda gid: {"currency": {}, "items": {int(gid): 1},
                                "roles": {}}
H.h_login_bonus(empty, [[17], [2]], [[42]], [], [])
assert empty.pushes[-1][1] == [[18], [0, 2]], empty.pushes[-1]
assert empty.state["login_bonus"]["groups"]["2"]["checked"] == 1, empty.state
print("L8 OK：空礼盒不消耗领取资格，修复后可重试")

print("ALL OK — 登录奖励 Sync/领奖/跨日/月循环")
