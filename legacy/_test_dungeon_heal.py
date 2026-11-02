"""副本"回复魔法"（S_DUNGEON cmd16 -> 272）+ 背包计数（BackpackInfo.quantity）自测。

背景（2026-10-11 用户实报）：
  ① リュック里有东西、外面显示 0/100 —— _BACKPACK_INFO 写死 quantity=0。
  ② 探索地"アクション"里放回复魔法没反应 —— 服务器没有 cmd16 分支，
     不回 272，客户端点完永远等（UseSkill -> SkillHandler 收 272 才复位）。

实机报文同款：skillId=160(ティア) 等，json=[[casterUid],[目标uid...]]。
"""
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


def cmd_pushes(conn, head):
    return [(s32, strs) for _, _, s32, strs in conn.pushes
            if s32 and s32[0] and s32[0][0] == head]


def use(conn, skill_id, caster_uid, target_uids):
    pkt = json.dumps([[caster_uid], list(target_uids)], separators=(",", ":"))
    DU.handler(conn, [[16], [skill_id]], [[pkt]])


# 与实机一致的队伍：deploy=[62105,302,5903,201]（下标 0-3 = Order）
DEPLOY = [62105, 302, 5903, 201]
BASE = {
    "deploy": DEPLOY,
    "role_hp": [4742, 500, 1870, 691],        # クロエ(302) 掉到 500 供回复
    "role_hp_max": [4742, 988, 1870, 691],
}

# ---- 1) ティア（160, power150 -> +300）回 クロエ（下标 1） ------------------
import battle as B

c = FakeConn(copy.deepcopy(BASE))
use(c, 160, "role-local-302", ["role-local-302"])
r = cmd_pushes(c, DU.C_USE_SKILL)
assert r, "应回 272"
arr = json.loads(r[-1][1][0][0])
# 2026-10-13 晚⑥：施法者在 272 里同时下发 EP 绝对值（cost=20，ティア）
ep302 = B._max_ep(c, 1)
assert arr == [None, {"hp": 800, "ep": ep302 - 20}], ("272 结构不对（位置/数值）", arr)
assert c.state["role_hp"][1] == 800, c.state["role_hp"]
assert c.state["role_ep"][1] == ep302 - 20
print("§1 ティア回复 OK:", arr)

# ---- 2) 满血时钳到上限（下标 0 已是 4742=cap，回复不变） -------------------
c2 = FakeConn(copy.deepcopy(BASE))
use(c2, 162, "role-local-201", ["role-local-62105"])       # ティアラル cost140
arr2 = json.loads(cmd_pushes(c2, DU.C_USE_SKILL)[-1][1][0][0])
# 施法者（下标 3，role 201）不在目标里也要下发自己的 EP（97-140 → 钳 0）
ep201 = B._max_ep(c2, 3)
assert arr2 == [{"hp": 4742}, None, None, {"ep": max(0, ep201 - 140)}], \
    ("满血应钳到 4742 + 施法者 EP", arr2)
print("§2 满血钳制 OK:", arr2)

# ---- 3) 群体目标（多次变血：セラス 166 给全队） ----------------------------
c3 = FakeConn(copy.deepcopy(BASE))
c3.state["role_hp"] = [4700, 500, 1800, 600]
use(c3, 166, "role-local-302",
    ["role-local-62105", "role-local-302", "role-local-5903", "role-local-201"])
arr3 = json.loads(cmd_pushes(c3, DU.C_USE_SKILL)[-1][1][0][0])
ep302b = B._max_ep(c3, 1)
assert arr3 == [{"hp": 4742}, {"hp": 800, "ep": ep302b - 50},
                {"hp": 1870}, {"hp": 691}], arr3
print("§3 群体回复 OK:", arr3)

# ---- 4) 表外技能：回空列表（不炸、不放数值） -------------------------------
c4 = FakeConn(copy.deepcopy(BASE))
use(c4, 999, "role-local-302", ["role-local-302"])
r4 = cmd_pushes(c4, DU.C_USE_SKILL)
assert r4 and r4[-1][1][0][0] == "[]", r4
assert c4.state["role_hp"] == BASE["role_hp"]
print("§4 表外技能回空 OK")

# ---- 5) 背包计数：quantity = 各页签已用槽位数 ------------------------------
# ⚠️ 2026-10-12 深夜7 改键空间：数组索引 = **BackpackType**（1=リュック、
# 2=倉庫、…、6=未鉴定），物品 bp 是 ClientBackpackType（2=随身、6=未鉴定）——
# 详见 handlers.backpack_info_json 注释（用户报"仓库显示14/100、リュック0/100"）
st = {"items": {"75153": {"a": 2, "slot": 1, "bp": 2},
                "80018": {"a": 4, "slot": 2, "bp": 2},
                "80001": {"a": 1, "slot": 3, "bp": 6}}}
info = json.loads(H.backpack_info_json(FakeConn(st)))
# wa288：リュック初始 20 / 未鉴定 20 / 倉庫初始 100（用户要求）。
assert info[0] == [20, 2, 180, 0], ("リュック(Bp1) 应计 2 格", info[0])
assert info[5] == [20, 1, 80, 0], ("未鉴定(Bp6) 应计 1 格", info[5])
assert info[1] == [100, 0, 180, 0] and len(info) == 16
print("§5 背包计数 OK: リュック=%s 未鉴定=%s 倉庫=%s"
      % (info[0][:2], info[5][:2], info[1][:2]))

print("ALL OK")
