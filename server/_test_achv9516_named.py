# -*- coding: utf-8 -*-
"""自测：指名召集（role_shop）→ 9516 计数修复（③⁷⁷c，2026-10-16）。

用户实报"新人训练16指名召集完不成"：9516「16 指名召集「みっしぃ」5回達成」
的计数原来只挂抽卡箱路径，指名召集（h_role_shop）漏接。现修：要請みっしぃ系
角色 → cum_gacha_mishi += times → 越 5 授予。
"""
import copy
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H          # noqa: E402
import rpc_ids as R           # noqa: E402

n = 0


def chk(name, cond):
    global n
    n += 1
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


class FakeConn(object):
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def base_state(item_id, amount, **extra):
    st = {
        "items": {str(item_id): {"a": amount, "slot": 11, "bp": 9}},
        "item_slot_next": 20, "roles_owned": [], "levels": {},
        "achievements": {}, "achv_cum": {}, "achv_rewarded": [],
    }
    st.update(extra)
    return st


def role_shop_rows():
    import json
    with open(os.path.join(HERE, "role_shop.json"), encoding="utf-8") as f:
        return json.load(f)


import achv as A  # noqa: E402

MISHI = A._mishi_roles()
rows = role_shop_rows().get("rows") or []
mishi_row = next(r for r in rows if int(r["role"]) in MISHI)
non_row = next(r for r in rows if int(r["role"]) not in MISHI)

# ---- T1: みっしぃ要請 ×5（一次）→ 计数 +5 → 9516 授予 ----
r = mishi_row
c = FakeConn(base_state(int(r["item"]), int(r["need"]) * 5))
H.h_role_shop(c, [[272], [int(r["role"]), 2, 5]], [], [], [])
chk("T1 回 528", c.pushes[-1][1][0][0] == 528)
chk("T1 计数 = +5", int(c.state["achv_cum"].get("cum_gacha_mishi") or 0) == 5)
chk("T1 9516 已授予", "9516" in (c.state.get("achievements") or {}))

# ---- T2: 边界（4 → ×1 → 5）恰好越阈 ----
c = FakeConn(base_state(int(r["item"]), int(r["need"])))
c.state["achv_cum"]["cum_gacha_mishi"] = 4
H.h_role_shop(c, [[272], [int(r["role"]), 2, 1]], [], [], [])
chk("T2 计数 = 5", int(c.state["achv_cum"]["cum_gacha_mishi"]) == 5)
chk("T2 9516 越阈授予", "9516" in (c.state["achievements"] or {}))

# ---- T3: 非みっしぃ要請 → 计数不动 ----
r2 = non_row
c = FakeConn(base_state(int(r2["item"]), int(r2["need"]) * 2))
H.h_role_shop(c, [[272], [int(r2["role"]), 2, 2]], [], [], [])
chk("T3 回 528", c.pushes[-1][1][0][0] == 528)
chk("T3 计数仍 0（非みっしぃ不计）",
    int(c.state["achv_cum"].get("cum_gacha_mishi") or 0) == 0)
chk("T3 9516 未授予", "9516" not in (c.state.get("achievements") or {}))

print("ALL OK (%d) — 指名召集 9516 计数链路通过" % n)
