"""装备养成规则：熟練度訓練（一次升 N 级、+9 升阶、稀有度门槛、成本累加）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import equipment as E                         # noqa: E402

W1, W2 = 400001, 400002


class Design:
    def table(self, name):
        return {
            "role": {201: {"_weapon": W1, "_armor": 500001, "_rarity": 1}, 202: {"_weapon": W1, "_rarity": 2}},
            "equipment": {W1: {"_equipUpgrade": 1000, "_nextEquipId": W2},
                          W2: {"_equipUpgrade": 2000, "_nextEquipId": 0, "_upgradeRarityRequirement": 2},
                          500001: {"_equipUpgrade": 0}},
            "upgrade": {**{1000 + i: {"_cost": 1000 + i} for i in range(10)}, **{2000 + i: {"_cost": 2000 + i} for i in range(10)}},
            "cost": {**{1000 + i: {"_currType": [16, 36], "_currAmount": [100 + i, 10], "_itemId": [3001], "_itemAmount": [1]}
                        for i in range(10)},
                     **{2000 + i: {"_currType": [16], "_currAmount": [1], "_itemId": [], "_itemAmount": []} for i in range(10)}},
        }[name]


P = E.Proficiency(Design())


def test_levels_and_costs_add_up():
    err, curr, items, eqid, lv = P.plan({}, 201, E.WEAPON, 3)
    assert (err, eqid, lv) == (E.OK, W1, 3)
    assert curr == {16: 100 + 101 + 102, 36: 30} and items == {3001: 3}


def test_rank_up_after_plus9_needs_rarity():
    s = {"equip_lv": {"201": [9, 0]}}
    assert P.plan(s, 201, E.WEAPON, 1)[0] == E.RARITY                  # ★1 不能升到要求 ★2 的下一阶
    s = {"equip_lv": {"202": [9, 0]}}
    err, curr, _, eqid, lv = P.plan(s, 202, E.WEAPON, 2)               # 升阶（第 9 行成本）后再 +1
    assert (err, eqid, lv) == (E.OK, W2, 1) and curr == {16: 109 + 1, 36: 10}


def test_max_rank_and_no_upgrade_chain():
    s = {"equip_ovr": {"202": [W2, 0]}, "equip_lv": {"202": [9, 0]}}
    assert P.plan(s, 202, E.WEAPON, 1)[0] == E.MAX_RANK               # 最后一阶 +9
    assert P.plan({}, 201, E.ARMOR, 1)[0] == E.MAX_RANK               # 没有熟練度链的装备
    assert P.plan({}, 201, E.WEAPON, 0)[0] == E.FAIL


def test_dirty_override_falls_back_to_base():
    s = {"equip_ovr": {"201": [410000, 0]}, "equip_lv": {"201": [0, 0]}}         # 旧版穿装写进去的物品 id
    assert P.current(s, 201, E.WEAPON) == (W1, 0)
