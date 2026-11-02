# -*- coding: utf-8 -*-
"""在线版训练潜在力上限（2026-10-31 用户）：

紫猫 21（バイオレット）→ HP/STR/DEF；粉猫 31（サクラ）→ EP/ATS/ADF。
在线版每个属性最多 +99 点；离线版 rules_offline.potential_cap()=0 不设限
（冻结基线，行为不变）。

C1 单项满 99 → 只从未满项里随机，不再往 99 上加
C2 三项全满 → 不增加
C3 98 → 99 允许
C4 粉猫的 EP/ATS/ADF 同样 99 上限
C5 role_def 载荷 attr_bonus 与账本一致
"""
import os
import sys

os.environ["AKATSUKI_RULES"] = "online"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import player_data as PD  # noqa: E402
import rewards as RW  # noqa: E402

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, m, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((m, uint32, sint32, strings))


class Rnd:
    """确定性随机：randint 取第 pick 个（过滤后的列表），random 固定。"""

    def __init__(self, pick=0, chance=0.0):
        self.pick = pick
        self.chance = chance

    def randint(self, a, b):
        v = a + self.pick
        return v if v <= b else b

    def random(self):
        return self.chance


def _state(ab=None, dupes=None):
    st = {"items": {}, "item_slot_next": 8,
          "roles_owned": [62105, 21, 31],
          "role_dupes": dupes or {},
          "role_dupe_serial": 20,
          "currencies": {"16": [5000000, 0]}, "levels": {}}
    if ab:
        st["role_attr_bonus"] = {"role-local-62105": dict(ab)}
    return st


def feed(ab, rid, pick=0):
    dupe = "role-local-%s#1" % rid
    c = C(_state(ab, {str(rid): [dupe]}))
    old = RW._RND
    RW._RND = Rnd(pick)
    try:
        ok, info = RW.train_role(c, "role-local-62105", [dupe])
    finally:
        RW._RND = old
    return c, ok, info


# C1 单项满 99：只从未满项里随机
c, ok, info = feed({"2": 99}, 21, pick=0)
ab = c.state["role_attr_bonus"]["role-local-62105"]
chk(ok and int(ab.get("2")) == 99, "C1a 满 99 的 HP 不再增加（%s）" % ab)
chk(int(ab.get("6", 0)) == 1 and int(ab.get("7", 0)) == 0,
    "C1b 随机只落在未满项 STR（%s）" % ab)

# C2 三项全满：不增加
c, ok, info = feed({"2": 99, "6": 99, "7": 99}, 21, pick=0)
ab = c.state["role_attr_bonus"]["role-local-62105"]
chk(ok and ab == {"2": 99, "6": 99, "7": 99},
    "C2 紫猫三项全满 → 不增加（%s）" % ab)

# C3 98 → 99 允许
c, ok, info = feed({"2": 98, "6": 99, "7": 99}, 21, pick=0)
ab = c.state["role_attr_bonus"]["role-local-62105"]
chk(ab.get("2") == 99 and ab.get("6") == 99 and ab.get("7") == 99,
    "C3 98→99 允许（%s）" % ab)

# C4 粉猫 31：EP/ATS/ADF 同样 99 上限
c, ok, info = feed({"4": 99, "8": 99, "9": 98}, 31, pick=0)
ab = c.state["role_attr_bonus"]["role-local-62105"]
chk(ab.get("4") == 99 and ab.get("8") == 99 and ab.get("9") == 99,
    "C4 粉猫满项跳过、98→99（%s）" % ab)

# C5 客户端载荷同步
c, ok, info = feed({"2": 99}, 21, pick=0)
rd = PD.role_def(62105, c, "role-local-62105")
chk(rd.get("attr_bonus") == c.state["role_attr_bonus"]["role-local-62105"],
    "C5 role_def.attr_bonus 与账本一致（%s）" % rd.get("attr_bonus"))

print("ALL OK — potential cap" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
