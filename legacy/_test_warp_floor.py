# -*- coding: utf-8 -*-
"""传送地板（七曜回廊等）回归：S_INTERACT kind=4 -> 534 REPLY_PLAYER_TRANSPORT。

2026-11-01 用户实报「时空回廊的传送地板无效」：
    楼层 32017_00002 的 104000288（51503/5002）踩上去，服务器只执行了空
    trigger 51503（AVG None），没有回 534，客户端不会移动。
    修复 = floor_warps.json（build_floor_warps.py 生成）+ dungeon.py 踩板时
    补发 534 [目标uid, 来源uid]。

覆盖：
  W1 数据表：41 层 / 128 个传送点；32017 各层成对；目标 uid 都在同层交互表里。
  W2 32017_00002 踩 104000288 -> 534 [104000103, 104000288]。
  W3 同一块板反复踩 -> 每次都回 534（不受 fired 一次性去重影响）。
  W4 非传送板 -> 不回 534。
  W5 三板布局（36505_00001）的兜底配对：两块侧板都回主板。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dungeon as D        # noqa: E402
import quests as Q         # noqa: E402

Q.persist = lambda conn: None


class C(object):
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, idx, uint32=None, sint32=None, strings=None, u64=None):
        self.pushes.append({"idx": idx, "u32": uint32, "s32": sint32,
                            "str": strings})


def base_state():
    return {
        "dungeon_section": 2013,     # 七曜セピス回廊（SEPITH_RUNS）
        # 抽签结果固定为 32017_00002（用户实报的那一层）
        "dungeon_floor_name": "32017_00002",
        "dungeon_floor_idx": 0,
        "dungeon_instance": 110,
        "deploy": [4705, 302, 62112, 62006],
        "quests": {},
        "fired_interact_triggers": [],
    }


def find_transport(c):
    out = []
    for p in c.pushes:
        s32 = p.get("s32") or []
        if s32 and s32[0] and s32[0][0] == D.C_PLAYER_TRANSPORT:
            out.append(s32[1] if len(s32) > 1 else [])
    return out


# ---- W1 数据表 -------------------------------------------------------------
W = D.FLOOR_WARPS
assert len(W) == 41, len(W)
assert sum(len(v) for v in W.values()) == 128, sum(len(v) for v in W.values())
assert W["32017_00002"] == {"104000103": 104000288,
                            "104000288": 104000103}, W["32017_00002"]
assert W["32017_00003"] == {"104000158": 104000273,
                            "104000273": 104000158,
                            "104000389": 104000434,
                            "104000434": 104000389}, W["32017_00003"]
for fl, m in W.items():
    items = D.FLOOR_INTERACTS.get(fl) or {}
    for uid, tgt in m.items():
        assert str(uid) in items, (fl, uid, "源不在本层交互表")
        assert str(tgt) in items, (fl, tgt, "目标不在本层交互表")
        assert uid != tgt, (fl, uid, "自指")
print("W1 OK：41 层 / 128 个传送点；32017 各层成对；源/目标都在本层交互表")

# ---- W2 踩板 -> 534 --------------------------------------------------------
c = C(base_state())
D.handler(c, [[D.S_INTERACT], [104000288, 4, 32, 8]], [[]])
tr = find_transport(c)
assert tr == [[104000103, 104000288]], tr
# 258 交互应答也要在，而且 534 必须**先于** 258 发：
# 客户端在 258 的 Dispatch 里当场执行指令集，后到的 534 会被清掉。
idx534 = idx258 = None
for i, p in enumerate(c.pushes):
    s32 = p.get("s32") or []
    if s32 and s32[0] == [D.C_PLAYER_TRANSPORT] and idx534 is None:
        idx534 = i
    if s32 and s32[0] == [D.C_INTERACT] and idx258 is None:
        idx258 = i
assert idx534 is not None and idx258 is not None, (idx534, idx258)
assert idx534 < idx258, (idx534, idx258, c.pushes)
print("W2 OK：32017_00002 踩 104000288 -> 534 [104000103, 104000288]（先于 258）")

# ---- W3 反复踩：不因 fired 去重而失效 --------------------------------------
c2 = C(base_state())
c2.state["fired_interact_triggers"] = [51503]
D.handler(c2, [[D.S_INTERACT], [104000288, 4, 32, 8]], [[]])
tr2 = find_transport(c2)
assert tr2 == [[104000103, 104000288]], tr2
print("W3 OK：trigger 已播过（fired 含 51503）仍然每次回 534")

# ---- W4 非传送板 -> 不回 534 ----------------------------------------------
c3 = C(base_state())
D.handler(c3, [[D.S_INTERACT], [999999999, 4, 1, 1]], [[]])
assert find_transport(c3) == [], find_transport(c3)
print("W4 OK：非传送板不回 534")

# ---- W5 三板布局兜底 -------------------------------------------------------
m = W["36505_00001"]
assert m["104000613"] == 104000537 and m["104000771"] == 104000537, m
assert m["104000537"] == 104000613, m
print("W5 OK：36505_00001 两块侧板 104000613/104000771 都回主板 104000537")

print("ALL OK")
