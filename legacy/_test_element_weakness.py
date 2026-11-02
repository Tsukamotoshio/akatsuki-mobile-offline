# -*- coding: utf-8 -*-
"""wa245：属性克制系统回归。

官方路径（akatuki 攻略 / 客户端 element_effect 表）：
  * 攻撃アーツ：skill._element（1地 2水 3火 4风 5时 6空 7幻）
  * 通常攻撃：skill._element=0，但用**攻击者 role._element**
    （人物头像上方的属性；官方「通常攻撃にも属性が付与」）
  * 守方 role._elementEffect → element_effect 行 / 100
    标准弱点 150（×1.5）、耐性 50（×0.5）；部分怪 200/175/130…
  * 守方属性有効率（RoleAttribute 51-57/58，状态/被动）→ 行值直接加减
    （例：風の信仰 風-30 → 150→120 / 100→70）
  * 攻方元素增伤 / 守方元素承伤（710-713）→ ×(1+±%/100)

E1 element_effect 查表：100113 地（风弱1.5/水抗0.5/火等倍）；
   100108 风（火弱1.5/风抗0.7）
E2 普攻属性回退：风角色 401 的普攻 8014 → 风(4)；技能 999999 → 0；
   敌方 100113 普攻 9001 → 地(1)
E3 player_damage：DEF=0 时风普攻 vs 地怪 = 无属性等倍 ×1.5，
   且 is_overcoming 标记为 1
E4 火魔法 180 vs 风怪 100108 = ×1.5（DEF=0）
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import quests as Q   # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa245"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---- E1 element_effect 查表 ----
assert B._element_multiplier(100113, 4) == (1.5, True, False)
assert B._element_multiplier(100113, 2) == (0.5, False, True)
assert B._element_multiplier(100113, 3) == (1.0, False, False)
assert B._element_multiplier(100108, 3) == (1.5, True, False)
assert B._element_multiplier(100108, 4) == (0.7, False, True)
print("E1 element_effect 标准弱点×1.5 / 耐性×0.5 / 等倍 OK")

# ---- E2 普攻属性回退 ----
c = FakeConn({"deploy": [401], "team_sub": [],
              "battle_mobs": {"roles": [100113], "lv": 1,
                              "spds": [10.0], "atk_list": [9001]}})
assert B._attack_element(c, 0, 8014, 0) == 4, B._attack_element(c, 0, 8014, 0)
assert B._attack_element(c, 0, 8214, 0) == 4, "反击也算普攻"
assert B._attack_element(c, 0, 999999, 0) == 0, "战技/非普攻无属性"
# 敌方 Order = 先发 1 人 → 1
assert B._attack_element(c, 1, 9001, 0) == 1, B._attack_element(c, 1, 9001, 0)
print("E2 普攻属性回退（风角色 401→4 / 地怪 100113→1）OK")

# ---- E3 风普攻 vs 地怪：DEF=0 时正好 ×1.5 ----
old_rand = B.PLAYER_DMG_RANDOM
B.PLAYER_DMG_RANDOM = 0.0
try:
    c3 = FakeConn({
        "deploy": [401], "team_sub": [], "roles_owned": [401],
        "battle_mobs": {"roles": [100113], "lv": 1, "spds": [10.0],
                        "defs": [0.0], "adfs": [0.0]},
        "player_name": "Tester",
        "role_hp": [1000], "role_hp_max": [1000],
    })
    c3.state["passive_fx"] = {"roles": {}, "auras": []}
    c3.state["passive_status_params"] = {}
    c3.state["pstatus"] = {}
    d_weak, _crit, es = B.player_damage(c3, 0, 8014, 1)
    d_neutral, _crit2, es2 = B.player_damage(c3, 0, 9001, 1)
    assert es == 1, ("风普攻应显示弱点", es)
    assert es2 == 0, ("非普攻应等倍", es2)
    assert d_neutral > 0 and d_weak > d_neutral, (d_weak, d_neutral)
    ratio = d_weak / float(d_neutral)
    assert abs(ratio - 1.5) < 0.01, (d_weak, d_neutral, ratio)
    print("E3 风普攻 vs 地怪 ×%.2f（is_overcoming=1）OK" % ratio)

    # ---- E4 火魔法 180 vs 风怪 100108 ----
    c4 = FakeConn({
        "deploy": [401], "team_sub": [], "roles_owned": [401],
        "battle_mobs": {"roles": [100108], "lv": 1, "spds": [10.0],
                        "defs": [0.0], "adfs": [0.0]},
        "player_name": "Tester",
        "role_hp": [1000], "role_hp_max": [1000],
    })
    c4.state["passive_fx"] = {"roles": {}, "auras": []}
    c4.state["passive_status_params"] = {}
    c4.state["pstatus"] = {}
    # 火魔法 180 是アーツ（ATS vs ADF），用 fire 元素
    assert B._attack_element(c4, 0, 180, 3) == 3
    d_fire, _c, es_fire = B.player_damage(c4, 0, 180, 1)
    assert es_fire == 1, ("火魔法打风怪应弱点", es_fire)
    # 同威力非元素物理 9001 仅作对照：元素倍率 1.0
    d_noelem, _c2, es_no = B.player_damage(c4, 0, 9001, 1)
    assert es_no == 0
    print("E4 火魔法 180 vs 风怪：弱点标记 OK（%s vs %s）"
          % (d_fire, d_noelem))
finally:
    B.PLAYER_DMG_RANDOM = old_rand

print("ALL OK（wa245 属性克制）")
