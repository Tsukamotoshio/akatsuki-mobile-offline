# -*- coding: utf-8 -*-
"""角色载荷按**实例 uid** 取潜在力/导力器（2026-11-01）。

用户实报：喂金猫时突然弹「潜在力+9」。根因是 `role_def` 用
`base_uid_of(rid)` 而不是调用方传入的实例 uid 读 `attr_bonus`/`orbments`：
- 队伍里改选某只複製体后，"代表实例"变化 → 同一实例的载荷在 0 与真实值
  之间跳，客户端训练结算（ShowAttrBonusUpgrade）把它当成本次增量；
- 同 rid 的複製体 #75/#76/#77 会共用同一份潜在力/石英。

P1 三个实例各自拿到自己的 attr_bonus
P2 三个实例各自拿到自己的主石英（quartz[0]）
P3 本体行（无 ledger）不带 attr_bonus
P4 队伍里选了 #1 时，role_def(rid, conn, #2) 仍取 #2 自己的数据
P5 uid=None 仍回退 base_uid_of（旧调用方不受影响）
"""
import os
import sys

os.environ["AKATSUKI_RULES"] = "online"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import player_data as PD  # noqa: E402

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


RID = 62105
BASE = "role-local-62105"
U1 = "role-local-62105#1"
U2 = "role-local-62105#2"


class C:
    def __init__(self, st):
        self.state = st
        self.addr = ("127.0.0.1", 1)

    def push(self, *a, **k):
        pass


def make(deploy_uids=None):
    st = {
        "roles_owned": [RID],
        "role_dupes": {str(RID): [U1, U2]},
        "role_attr_bonus": {U1: {"6": 3}, U2: {"8": 2}},
        "orbments": {
            U1: {"master_iid": 91002, "iids": {}},
            U2: {"master_iid": 90507, "iids": {}},
        },
    }
    if deploy_uids:
        st["deploy_uids"] = deploy_uids
    return C(st)


c = make()
p = PD.roles_payload(c)
by_uid = {v.get("uid"): v for v in p.values()}

# P1
chk(by_uid.get(U1, {}).get("attr_bonus") == {"6": 3},
    "P1a #1 只带自己的潜在力（%s）" % by_uid.get(U1, {}).get("attr_bonus"))
chk(by_uid.get(U2, {}).get("attr_bonus") == {"8": 2},
    "P1b #2 只带自己的潜在力（%s）" % by_uid.get(U2, {}).get("attr_bonus"))
chk(not by_uid.get(BASE, {}).get("attr_bonus"),
    "P1c 本体行不带潜在力（%s）" % by_uid.get(BASE, {}).get("attr_bonus"))

# P2
chk((by_uid.get(U1, {}).get("quartz") or [0])[0] == 91002,
    "P2a #1 主石英 91002（%s）" % by_uid.get(U1, {}).get("quartz"))
chk((by_uid.get(U2, {}).get("quartz") or [0])[0] == 90507,
    "P2b #2 主石英 90507（%s）" % by_uid.get(U2, {}).get("quartz"))

# P3
chk("attr_bonus" not in (by_uid.get(BASE) or {}),
    "P3 本体行没有 attr_bonus 字段")

# P4 队伍选中 #1，但仍按传入实例 uid 取 #2 的数据
c2 = make(deploy_uids=[U1])
d2 = PD.role_def(RID, c2, U2)
chk(d2.get("uid") == U2 and d2.get("attr_bonus") == {"8": 2},
    "P4 队伍选 #1 时 role_def(#2) 仍是 #2 的数据（%s）"
    % d2.get("attr_bonus"))
chk((d2.get("quartz") or [0])[0] == 90507,
    "P4b 队伍选 #1 时 #2 的主石英不串（%s）" % d2.get("quartz"))

# P5 uid=None 回退 base_uid_of
d0 = PD.role_def(RID, make(deploy_uids=[U1]))
chk(d0.get("uid") == U1, "P5 uid=None 回退 base_uid_of（%s）"
    % d0.get("uid"))

print("ALL OK — role payload instances" if not FAIL
      else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
