# -*- coding: utf-8 -*-
"""导力器载荷**逐实例**下发（2026-11-01 用户第 2 条）。

用户实报：导力器面板切不到别的角色，只能看主角。根因是 `_orbment_payload`
按 `roles_owned` + `base_uid_of` 每个 rid 只发一个代表实例——複製体
（role-local-<rid>#N）没有 Orbment 条目，客户端 HasOrbment(uid)=false。

O1 本体 + 全部複製体都有 orbments 条目（不再按 rid 去重）
O2 每个实例的槽石英/开槽 rank 取自己的账本，不串
O3 role_def.orbment[] 按实例 uid 算（複製体的开槽等级进 MAX EP）
O4 觉醒覆写 uid（62106 用 role-local-62105）仍能被找到
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import handlers as H  # noqa: E402
import player_data as PD  # noqa: E402

FAIL = []


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, st):
        self.state = st
        self.addr = ("127.0.0.1", 1)

    def push(self, *a, **k):
        pass


U1 = "role-local-62105#1"
U2 = "role-local-62105#2"
BASE = "role-local-62105"

c = C({
    "roles_owned": [201, 62105],
    "role_dupes": {"62105": [U1, U2]},
    "orbments": {
        U1: {
            "iids": {"1": 300001},
            "slots": {"1": 9001},
            "ranks": {"1": 2},
        },
        U2: {"iids": {}, "slots": {}, "ranks": {"2": 1}},
    },
    "items": {
        "300001": {"a": 1, "slot": 9001, "bp": 8},
    },
})

raw = json.loads(H._orbment_payload(c))["orbments"]

# ---- O1 每个实例一条 -----------------------------------------------------
chk("role-local-201" in raw, "O1a 主角 201 本体有条目", sorted(raw))
chk(BASE in raw, "O1b 62105 本体有条目", sorted(raw))
chk(U1 in raw, "O1c 62105#1 複製体有条目（旧版没有）", sorted(raw))
chk(U2 in raw, "O1d 62105#2 複製体有条目（旧版没有）", sorted(raw))
chk(len(raw) == 4, "O1e 条目数 = 实例数（4）", len(raw))

# ---- O2 各自账本 --------------------------------------------------------
chk(raw[U1]["slot_quartz_iids"] == {"1": 300001} and
    raw[U1]["slot_quartz_sids"] == {"1": 9001},
    "O2a #1 的槽1 石英", raw[U1]["slot_quartz_iids"])
chk(raw[U2]["slot_quartz_iids"] == {},
    "O2b #2 不串 #1 的石英", raw[U2]["slot_quartz_iids"])
chk(int(raw[U1]["slot_ranks"].get("1") or 0) == 2,
    "O2c #1 槽1 rank=2", raw[U1]["slot_ranks"])
chk(int(raw[U2]["slot_ranks"].get("1") or 0) == 0,
    "O2d #2 槽1 仍是未开封", raw[U2]["slot_ranks"])
chk(int(raw[U2]["slot_ranks"].get("3") or 0) == 1,
    "O2e #2 保留设计默认槽3 rank=1", raw[U2]["slot_ranks"])

# ---- O3 role_def 按实例 --------------------------------------------------
d1 = PD.role_def(62105, c, U1)
d2 = PD.role_def(62105, c, U2)
chk(d1["orbment"][1] == 2, "O3a #1 的 orbment[1]=2", d1["orbment"])
chk(d2["orbment"][1] == 0, "O3b #2 的 orbment[1]=0", d2["orbment"])
chk(d2["orbment"][3] == 1, "O3c #2 的设计默认槽3=1", d2["orbment"])
chk(d1["uid"] == U1 and d2["uid"] == U2, "O3d uid 各自正确",
    (d1["uid"], d2["uid"]))

# ---- O4 覚醒覆写：62106 的实例 uid 是 role-local-62105 -------------------
c4 = C({
    "roles_owned": [62106],
    "role_uid_override": {"62106": BASE},
    "orbments": {BASE: {"ranks": {"1": 2}}},
    "items": {},
})
raw4 = json.loads(H._orbment_payload(c4))["orbments"]
chk(BASE in raw4, "O4a 覆写 uid 有条目", sorted(raw4))
chk(int(raw4[BASE]["slot_ranks"].get("1") or 0) == 2,
    "O4b 覆写实例的 rank 正确", raw4[BASE]["slot_ranks"])

print()
print("ALL OK — orbment instances" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
