# -*- coding: utf-8 -*-
"""③⁷⁹i 星盘（メディカルクォーツ）数据同步自测。

用户实报："orbment一打开就是这个界面"（截图：panel_star_plate 的
star_strengthen_panel，Label 是 prefab 默认占位 TestTestName，星石列表
0/0）。根因：服务器没实现 StarPlate 协议，所有角色无数据。

2026-10-21（用户第 11 条）改版：
  * LINE 初始必须是「なし」：choose=0 / open={}（旧版白送组 1=战技強化1）；
  * 旧档 v1（open={"1":1}, choose=1）迁移为 none；
  * 登录一次性发 LINE開放設計図（item 3067）×50（解锁按钮客户端要查材料）。

覆盖：
  SP1 payload 初始 none / 空星石
  SP1b 旧档迁移
  SP2 push_all 每角色一包 + 設計図只发一次
  SP3 上行 cmd1 选组 → 账本 + 重推
  SP4 上行 cmd2 开组 → 扣 3067 + 账本 + 重推
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import items as IT      # noqa: E402
import quests as Q      # noqa: E402
import rpc_ids as R     # noqa: E402
import starplate as SP  # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def last_payload(c):
    ps = [p for p in c.pushes if p[0] == R.C_STAR_PLATE
          and p[1] and p[1][0] and p[1][0][0] == 1 and p[3]]
    assert ps, "没有 StarPlate cmd1 推送: %s" % c.pushes
    strings = ps[-1][3][0]
    return strings[0], json.loads(strings[1])


# SP1 数据：62112 的 role_group = 6601；初始 LINE = なし
c = FakeConn({"roles_owned": [2505, 302, 62112, 62006]})
j = json.loads(SP.payload_json(c, "role-local-62112", SP._role_group(62112)))
assert j["role_group_id"] == 6601, j
assert j["choose_slot_skill_group_id"] == 0, j
assert j["star_stone_list"] == {}, j
assert j["open_slot_skill_group_list"] == {}, j
assert j["attr_sum_list"] == {}, j
print("SP1 OK：payload role_group=6601 / LINE 初始 none / 空星石")

# SP1b 旧档迁移：白送的组 1 撤销、choose 1 → 0；付费开的其它组保留
c1 = FakeConn({"star_plates": {
    "role-local-62112": {
        "role_group_id": 6601,
        "choose_slot_skill_group_id": 1,
        "star_stone_list": {},
        "open_slot_skill_group_list": {"1": 1, "3": 1},
        "attr_sum_list": {},
    }}})
e = SP.entry_of(c1, "role-local-62112", 6601)
assert e["choose_slot_skill_group_id"] == 0, e
assert "1" not in e["open_slot_skill_group_list"], e
assert e["open_slot_skill_group_list"].get("3") == 1, e
assert int(e.get("_v")) == 2
print("SP1b OK：旧档撤销白送组1（保留付费组3），choose→0")

# SP2 push_all：4 个角色 4 包 + 設計図 50（第二次不再发）
c2 = FakeConn({"roles_owned": [2505, 302, 62112, 62006]})
n = SP.push_all(c2)
assert n == 4, n
assert IT.count(c2, 3067) == 50, IT.count(c2, 3067)
n2 = SP.push_all(c2)
assert IT.count(c2, 3067) == 50, "設計図不应重复发放"
uids = [p[3][0][0] for p in c2.pushes
        if p[0] == R.C_STAR_PLATE and p[3]]
assert "role-local-62112" in uids, uids
print("SP2 OK：push_all 推送 %d 个角色；設計図 ×50 只发一次" % n)

# SP3 选 LINE 组 cmd1：[3] + [uid]
c3 = FakeConn({"roles_owned": [62112]})
SP.handle(c3, [[1], [3]], [], [], [["role-local-62112"]])
assert c3.state["star_plates"]["role-local-62112"][
    "choose_slot_skill_group_id"] == 3, c3.state["star_plates"]
uid3, j3 = last_payload(c3)
assert uid3 == "role-local-62112" and j3["choose_slot_skill_group_id"] == 3, j3
print("SP3 OK：cmd1 选组 3 → 账本 + 重推")

# SP4 开放 LINE 组 cmd2：[2] + [uid]
c4 = FakeConn({"roles_owned": [62112], "items": {}, "item_slot_next": 1})
IT.grant(c4, 3067, 1)
SP.handle(c4, [[2], [2]], [], [], [["role-local-62112"]])
assert c4.state["star_plates"]["role-local-62112"][
    "open_slot_skill_group_list"]["2"] == 1, c4.state["star_plates"]
uid4, j4 = last_payload(c4)
assert j4["open_slot_skill_group_list"]["2"] == 1, j4
assert IT.count(c4, 3067) == 0, "开放组应扣除 3067×1"
print("SP4 OK：cmd2 开放组 2 → 扣费 + 账本 + 重推")

print("ALL OK")
