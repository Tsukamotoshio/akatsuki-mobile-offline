# -*- coding: utf-8 -*-
"""同名角色当素材（2026-11-01 用户裁定原版规则 1/2/3）。

原版（雛鳥ブログ + 游戏内说明 4092/4048/2000501）：
  同キャラでの訓練・覚醒・究極覚醒はレインボー・グレン・クロガネを同時に
  使うのと同効果 = 覚醒 100% 成功 + クラフトレベル +1 + 究極覚醒の素材可。
  同名 = 本体 / 複製体 / 不同衣装 / 不同稀有度档（以 role_group 判定）。

覆盖：
  S1 同名判定（同组/异组/组 0）
  S2 训练：不同衣装同名素材 → 正常消耗 + 给经验 + 战技升级 1 次
  S3 训练：两只同名複製体 → 战技升级 2 次（每只一次）
  S4 训练：红猫 91 仍只升级 1 次（不与同名路径重复）
  S5 覚醒 type1：同名素材把基础成功率 20% 抬到 100%
  S6 覚醒成功：每只同名素材触发一次战技升级
  S7 究極覚醒 type2：同名素材 rank=0 也可当黑铁咪西使用
  S8 异组素材 type2 仍拒绝；type1 异组成功也不触发战技升级
"""
import copy
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import player_data as PD    # noqa: E402
import rewards as R         # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.account_uid = "u-samename"
        self.username = "tester"
        self.addr = ("test", 0)
        self.real_port = 0
        self.pushes = []

    def push(self, *a, **k):
        pass


def state(owned, dupes=None, override=None):
    return {
        "items": {}, "item_slot_next": 8,
        "roles_owned": list(owned),
        "role_dupes": dupes or {},
        "role_uid_override": override or {},
        "role_base_gone": [],
        "role_dupe_serial": 300,
        "role_lv": {},
        "deploy": [], "team_sub": [],
        "deploy_uids": [], "team_sub_uids": [],
        "currencies": {"16": [5000000, 0]},
        "levels": {},
    }


def with_craft_counter(fn):
    """临时替换 craft_upgrade_once，返回 (调用 rid 列表, 结果)。"""
    calls = []
    orig = R.craft_upgrade_once
    R.craft_upgrade_once = lambda conn, rid: (calls.append(int(rid)), 9001)[1]
    try:
        out = fn()
    finally:
        R.craft_upgrade_once = orig
    return calls, out


def gain_of(info):
    m = re.search(r"gain=(\d+)", info or "")
    return int(m.group(1)) if m else 0


# ---- S1 同名判定 ---------------------------------------------------------
chk(R.is_same_character(6606, 6606), "S1a 同 rid = 同名")
chk(R.is_same_character(6606, 62106), "S1b 不同衣装（普通/制服莉夏）= 同名")
chk(R.is_same_character(6605, 6606), "S1c 同组不同稀有度档 = 同名")
chk(R.is_same_character(62106, 62112), "S1d 究极觉醒形态 = 同名")
chk(not R.is_same_character(6606, 2405), "S1e 异组 != 同名")
chk(not R.is_same_character(6606, 91), "S1f 猫素材 != 同名")
chk(not R.is_same_character(100017, 100018),
    "S1g role_group=0 的行只认同 rid（不误判）")

# ---- S2 训练：不同衣装同名素材 ------------------------------------------
c = FakeConn(state([6606, 62106], {"62106": ["role-local-62106#200"]}))
calls, (ok, info) = with_craft_counter(
    lambda: R.train_role(c, "role-local-6606", ["role-local-62106#200"]))
chk(ok, "S2a 同名衣装当训练素材应成功（%s）" % (info,))
chk(gain_of(info) > 0, "S2b 同名素材正常给经验（%s）" % (info,))
chk(c.state["role_dupes"].get("62106") == [], "S2c 素材实例被消耗")
chk(calls == [6606], "S2d 每只同名素材触发一次战技升级（calls=%r）" % (calls,))

# ---- S3 训练：两只同名複製体 → 两次升级 ----------------------------------
c = FakeConn(state([6606], {"6606": ["role-local-6606#101",
                                    "role-local-6606#102"]}))
calls, (ok, info) = with_craft_counter(
    lambda: R.train_role(c, "role-local-6606",
                         ["role-local-6606#101", "role-local-6606#102"]))
chk(ok and gain_of(info) > 0, "S3a 两只同名复製体都算素材（%s）" % (info,))
chk(calls == [6606, 6606], "S3b 每只各触发一次战技升级（calls=%r）" % (calls,))

# ---- S4 训练：红猫 91 不重复计数 ----------------------------------------
c = FakeConn(state([6606, 91], {"91": ["role-local-91#300"]}))
calls, (ok, info) = with_craft_counter(
    lambda: R.train_role(c, "role-local-6606", ["role-local-91#300"]))
chk(ok, "S4a 红猫素材训练成功（%s）" % (info,))
chk(calls == [6606], "S4b 红猫只触发 1 次（calls=%r）" % (calls,))

# ---- S5/S6 覚醒 type1：同名素材 = 彩虹咪西 100% + 红猫升级 --------------
REAL_ADV = R._ROLE_ADVANCE
R._ROLE_ADVANCE = {
    "roles": {
        "6605": {"rarity": 5, "role_group": 6601, "craft_group": 6601,
                 "next": 6606, "upgrade_request": 9001},
        "6606": {"rarity": 6, "role_group": 6601, "craft_group": 6601},
        "62105": {"rarity": 5, "role_group": 6601, "craft_group": 6601,
                  "upgrade_bonus_chance": 0},
        "91": {"rarity": 5, "role_group": 91, "craft_group": 0,
               "upgrade_bonus_chance": 0, "catalyst": 0},
    },
    "upgrades": {"9001": {"chance": 20, "condition1": 0, "cost": 0}},
    "costs": {},
}
try:
    c = FakeConn(state([6605, 62105], {"62105": ["role-local-62105#9"]}))
    calls, (ok, info) = with_craft_counter(
        lambda: R.advance_role(c, "role-local-6605",
                               ["role-local-62105#9"], atype=1, roll=100))
    chk(ok, "S5a 同名素材把 20%% 基础成功率抬到 100%%（roll=100 也成功：%s）"
        % (info,))
    chk("chance=100%" in (info or ""), "S5b 日志显示 chance=100%%（%s）" % (info,))
    chk(6606 in c.state["roles_owned"] and 6605 not in c.state["roles_owned"],
        "S5c 变身为 6606")
    chk(calls == [6606], "S6 覚醒成功 → 同名素材触发一次战技升级（calls=%r）"
        % (calls,))

    # ---- S7 究極覚醒 type2：同名 rank=0 也可当黑铁咪西 ------------------
    R._ROLE_ADVANCE = {
        "roles": {
            "62112": {"rarity": 6, "role_group": 6601, "craft_group": 6601,
                      "special_next": 62112, "special_upgrade_request": 9002,
                      "special_upgrade_roles": [],
                      "special_upgrade_material_rank": 7},
            "62106": {"rarity": 6, "role_group": 6601, "craft_group": 6601,
                      "special_upgrade_material_rank": 0},
            "2405": {"rarity": 5, "role_group": 2401, "craft_group": 2401,
                     "special_upgrade_material_rank": 0},
            # S8c 用：异组同稀有度普通覚醒
            "6605": {"rarity": 5, "role_group": 6601, "craft_group": 6601,
                     "next": 6606, "upgrade_request": 9001},
            "6606": {"rarity": 6, "role_group": 6601, "craft_group": 6601},
            "91": {"rarity": 5, "role_group": 91, "craft_group": 0,
                   "upgrade_bonus_chance": 0, "catalyst": 0},
        },
        "upgrades": {"9002": {"chance": 100, "condition1": 0, "cost": 0},
                     "9001": {"chance": 20, "condition1": 0, "cost": 0}},
        "costs": {},
    }
    c = FakeConn(state([62112, 62106],
                       {"62106": ["role-local-62106#75"]}))
    calls, (ok, info) = with_craft_counter(
        lambda: R.advance_role(c, "role-local-62112",
                               ["role-local-62106#75"], atype=2, roll=1))
    chk(ok, "S7a 同名 rank=0 素材可当究極覚醒素材（黑猫效果：%s）" % (info,))
    chk(calls == [62112], "S7b 究極覚醒成功也触发同名战技升级（calls=%r）"
        % (calls,))

    # ---- S8 异组素材：type2 拒绝 / type1 成功但不升级 -------------------
    c = FakeConn(state([62112, 2405], {"2405": ["role-local-2405#1"]}))
    calls, (ok, info) = with_craft_counter(
        lambda: R.advance_role(c, "role-local-62112",
                               ["role-local-2405#1"], atype=2, roll=1))
    chk(not ok, "S8a 异组素材究極覚醒仍拒绝（%s）" % (info,))
    chk(calls == [], "S8b 拒绝时不触发战技升级")

    c = FakeConn(state([6605, 91], {"91": ["role-local-91#301"]}))
    calls, (ok, info) = with_craft_counter(
        lambda: R.advance_role(c, "role-local-6605",
                               ["role-local-91#301"], atype=1, roll=10))
    chk(ok, "S8c 异组同稀有度素材普通覚醒可成功（chance=20, roll=10）")
    chk(calls == [], "S8d 非同名胜负不触发战技升级（calls=%r）" % (calls,))
finally:
    R._ROLE_ADVANCE = REAL_ADV

print()
print("ALL OK — same role material" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
