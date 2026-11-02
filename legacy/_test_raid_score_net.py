# -*- coding: utf-8 -*-
"""2026-10-27 用户第 3 条：世界BOSS 战斗中右上角分数只跟 BOSS 初始 HP 有关。

旧实现发 challenge_dmg（累计实际伤害）→ BOSS 吃 AT 奖励回血后分数会 >
初始 HP（实机 11xx 万）。新 _raid_score = 开局 HP − 当前 HP，夹 [0, 开局 HP]。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def conn(hp_before=10_000_000, cur=None, dmg=0):
    return C({"battle_type": 2,
              "challenge_boss": {"hp_before": hp_before, "hp_max": hp_before},
              "challenge_dmg": dmg,
              "mob_hp": [float(hp_before if cur is None else cur)]})


# N1 满血 → 0
c = conn()
assert B._raid_score(c) == 0, B._raid_score(c)

# N2 打掉 300 万 → 300 万
c = conn(cur=7_000_000, dmg=3_000_000)
assert B._raid_score(c) == 3_000_000, B._raid_score(c)

# N3 回血导致累计伤害 > 净伤害：分数按净伤害
c = conn(cur=8_500_000, dmg=2_500_000)      # 累计 250 万，但只掉了 150 万
assert B._raid_score(c) == 1_500_000, B._raid_score(c)

# N4 回血把当前 HP 抬到开局以上（上限 hp_max）：分数夹到 0，不出现负数
c = conn(cur=10_500_000, dmg=1_000_000)
assert B._raid_score(c) == 0, B._raid_score(c)

# N5 击杀：分数 = 开局 HP，绝不超过
c = conn(cur=0, dmg=12_000_000)
assert B._raid_score(c) == 10_000_000, B._raid_score(c)

# N6 非挑战战斗 → None
c = C({"battle_type": 1})
assert B._raid_score(c) is None

# N7 没有 challenge_boss（老测试/异常路径）→ 退回 challenge_dmg
c = C({"battle_type": 2, "challenge_dmg": 1234})
assert B._raid_score(c) == 1234

# N8 _raid_add_damage 的 227 也发净值（先改 mob_hp）
c = conn(cur=9_000_000, dmg=0)
B._raid_add_damage(c, 500_000)
p227 = [p for p in c.pushes if p[1] and p[1][0][0] == B.C2_TOTAL_DAMAGE]
assert p227 and p227[-1][2] == [[1_000_000]], p227

print("ALL OK — raid score = 开局HP − 当前HP（回血不计分）")
