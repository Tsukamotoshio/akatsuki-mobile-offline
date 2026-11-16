"""角色养成的计算（services/role_growth.py）：升级、训练的经验和费用、运气、觉醒成功率和结果。手写的小表。"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import role_growth as G                       # noqa: E402


def role(rid, group, level_group, rarity=4, nxt=0, request=0, special=0, special_request=0, training=1, bonus=10,
         catalyst=0, special_num=1, special_rank=6, consume=1, bonus_group=0):
    return {"_id": rid, "_roleGroup": group, "_levelGroup": level_group, "_rarity": rarity, "_next": nxt,
            "_upgradeRequest": request, "_specialNext": special, "_specialUpgradeRequest": special_request,
            "_trainingGroup": training, "_upgradeBonusChance": bonus, "_catalyst": catalyst,
            "_specialCatalystNum": special_num, "_specialCatalystRank": special_rank,
            "_consumeContext": consume, "_attrBonusGroup": bonus_group}


class Design:
    tables = {
        # 等级组 1：1 – 4 级，升级要 100 / 200 / 300；等级组 2：1 – 3 级，第 2 级不自动升级
        # 等级组 3：30 – 32 级（最低级不是 1），升级要 500 / 600
        "level": {1: {"_lvMin": 1, "_lvMax": 4, "_ivalIdStart": 11}, 2: {"_lvMin": 1, "_lvMax": 3, "_ivalIdStart": 21},
                  3: {"_lvMin": 30, "_lvMax": 32, "_ivalIdStart": 31}},
        "level_ival": {11: {"_xpCap": 100, "_lvAutoUpdate": True}, 12: {"_xpCap": 200, "_lvAutoUpdate": True},
                       13: {"_xpCap": 300, "_lvAutoUpdate": True}, 14: {"_xpCap": 999, "_lvAutoUpdate": True},
                       21: {"_xpCap": 50, "_lvAutoUpdate": True}, 22: {"_xpCap": 50, "_lvAutoUpdate": False},
                       23: {"_xpCap": 50, "_lvAutoUpdate": True},
                       31: {"_xpCap": 500, "_lvAutoUpdate": True}, 32: {"_xpCap": 600, "_lvAutoUpdate": True},
                       33: {"_xpCap": 999, "_lvAutoUpdate": True}},
        "role": {r["_id"]: r for r in (
            role(104, 100, 1, nxt=105, request=9001, special=104, special_request=9002, special_num=3),
            role(105, 100, 2, rarity=5),
            role(204, 200, 1, training=2, bonus=7),                # 别的角色
            role(304, 300, 1, bonus=25, catalyst=1),               # 万能觉醒素材
            role(404, 400, 1, rarity=7, nxt=999, request=9001),    # 下一形态不存在
            role(504, 500, 1, nxt=505, request=9001, special=506, special_request=9002),
            role(505, 500, 3), role(506, 500, 3),                  # 觉醒后的等级组从 30 级起
            role(604, 600, 1, bonus=100, catalyst=16),             # 别的标志位：不是万能素材
            role(605, 600, 1, bonus=30, catalyst=17),
            role(804, 800, 1, rarity=8, nxt=804, request=9001),    # 下一形态是自己
            role(900, 0, 0, rarity=0),                             # 占位行：没有等级组
            role(21, 21, 1, catalyst=8, bonus_group=2, consume=7),     # 紫咪西：潜在力 1 点；不能训练的素材（consume 7 = 解雇 + 训练... 见下）
            role(91, 91, 1, catalyst=2),                           # 火焰咪西：战技
            role(41, 41, 1, catalyst=4),                           # 水蓝咪西：指挥技能
            role(1, 1, 1, consume=0),                              # 什么都不能当素材
        )},
        "role_consume_context": {0: {"_flags": [False] * 4}, 1: {"_flags": [True] * 4}, 2: {"_flags": [True, False, False, False]},
                                 6: {"_flags": [True, True, False, False]}, 7: {"_flags": [True, False, True, False]}},
        "role_attribute_bonus": {2: {"_diceCount": 1, "_attrID_1": 2, "_point_1": 1, "_attrID_2": 6, "_point_2": 1, "_attrID_3": 7,
                                     "_point_3": 1, **{"_attrID_%d" % i: 0 for i in range(4, 11)},
                                     **{"_point_%d" % i: 0 for i in range(4, 11)}},
                                 5: {"_diceCount": 5, "_attrID_1": 2, "_point_1": 10, "_attrID_2": 4, "_point_2": 10,
                                     **{"_attrID_%d" % i: 0 for i in range(3, 11)}, **{"_point_%d" % i: 0 for i in range(3, 11)}}},
        "role_attribute_bonus_rule": {1: {"_attrID": 2, "_maxPoint": 99}, 2: {"_attrID": 4, "_maxPoint": 15}, 3: {"_attrID": 6, "_maxPoint": 99},
                                      4: {"_attrID": 7, "_maxPoint": 99}},
        "role_training": {1: {"_group": 1, "_lv": 1, "_xp": 150, "_currency_type": 16, "_currency_amount": 40},
                          2: {"_group": 1, "_lv": 2, "_xp": 400, "_currency_type": 16, "_currency_amount": 90},
                          3: {"_group": 2, "_lv": 1, "_xp": 30, "_currency_type": 36, "_currency_amount": 5}},
        "upgrade": {9001: {"_chance": 40, "_cost": 9001}, 9002: {"_chance": 95, "_cost": 7002}},
    }

    def table(self, name):
        return self.tables[name]

    def row(self, name, rid):
        return self.tables[name].get(rid)


D = Design()


def unit(rid, level=1, xp=0, luck=0):
    return {"id": rid, "level": level, "xp": xp, "luck": luck}


def test_add_xp_levels_up_and_stops_at_the_cap():
    assert G.xp_caps(D, 1) == ({1: 100, 2: 200, 3: 300, 4: 0}, 1, 4)
    assert G.add_xp(D, 1, 1, 30, 60) == (1, 90, 0)
    assert G.add_xp(D, 1, 1, 30, 70) == (2, 0, 0)                  # 正好升级
    assert G.add_xp(D, 1, 1, 30, 70 + 200 + 10) == (3, 10, 0)      # 连升两级
    assert G.add_xp(D, 1, 3, 250, 80) == (4, 0, 30)                # 到满级，多出来的是溢出
    assert G.add_xp(D, 1, 4, 0, 500) == (4, 0, 500) and G.add_xp(D, 1, 2, 5, 0) == (2, 5, 0)
    assert G.add_xp(D, 2, 1, 0, 500) == (2, 50, 0)                 # 第 2 级不自动升级：停在满经验，不算溢出
    assert G.xp_caps(D, 3) == ({30: 500, 31: 600, 32: 0}, 30, 32)
    assert G.add_xp(D, 3, 30, 100, 400 + 50) == (31, 50, 0) and G.add_xp(D, 3, 31, 0, 700) == (32, 0, 100)


def test_training_sums_xp_and_cost_per_material_level():
    r = G.training(D, unit(104, 1, 30, luck=10),
                   [unit(104, 1, luck=5), unit(104, 1, luck=7), unit(204, 1, luck=50), unit(204, 9), unit(777)])
    assert r["gained"] == 150 + 150 + 30 and r["cost"] == {16: 80, 36: 5}       # 查不到训练行、查不到角色的素材不算
    assert (r["level"], r["xp"], r["overflow"]) == (3, 60, 0)                   # 30 + 330 = 100 + 200 + 60 → 第 3 级 60
    assert r["luck"] == 22                                                      # 只加同角色组的运气
    assert G.luck_after(D, unit(104, luck=90), [unit(105, luck=30)]) == 100     # 觉醒后的形态也是同一组；上限 100
    assert G.training(D, unit(104, 3, 250), [unit(104, 2)])["overflow"] == 350     # 400 里 50 用来升满级
    assert G.training(D, unit(777), [unit(104)]) is None and G.training(D, unit(900), [unit(104)]) is None


def test_advancing_chance_result_and_requirements():
    a = G.advancing(D, unit(104, 4, luck=3), [unit(104, luck=4), unit(204), unit(304)])
    assert a == {"id": 105, "level": 1, "luck": 7, "chance": 40 + 10 + 25, "cost": 9001, "ready": True, "required": 4,
                 "required_rarity": 4}
    assert G.advancing(D, unit(104, 3), [])["ready"] is False and G.advancing(D, unit(104, 4), [])["chance"] == 40
    assert G.advancing(D, unit(104, 4), [unit(304)] * 4)["chance"] == 100       # 上限 100
    s = G.advancing(D, unit(104, 4), [], special=True)                          # 特殊觉醒、形态不变：到最高级；素材照表里写的
    assert (s["id"], s["level"], s["chance"], s["cost"]) == (104, 4, 95, 7002)
    assert (s["required"], s["required_rarity"]) == (3, 6)
    assert G.advancing(D, unit(105, 3), []) is None and G.advancing(D, unit(404, 4), []) is None    # 没有下一形态
    assert G.advancing(D, unit(777), []) is None and G.advancing(D, unit(204, 4), [], special=True) is None
    assert G.advancing(D, unit(104, 4), [unit(604), unit(605)])["chance"] == 40 + 30    # 只认标志位 1
    assert G.advancing(D, unit(504, 4), [])["level"] == 30                      # 新形态等级组的最低级
    assert G.advancing(D, unit(504, 4), [], special=True)["level"] == 30        # 特殊觉醒换了形态：也是最低级
    assert G.advancing(D, unit(804, 4), []) is None                             # 普通觉醒、形态不变：不开放
    assert [G.required_materials({"_rarity": n}) for n in range(9)] == [(0, 0), (1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (5, 6),
                                                                       (5, 7), (0, 8)]


class Seq:
    """randrange 按给的顺序返回下标（超出就取第一个）。"""
    def __init__(self, *picks):
        self.picks = list(picks)

    def randrange(self, n):
        return self.picks.pop(0) if self.picks else 0


def test_consumable_reads_the_consume_context_flags():
    assert G.consumable(D, D.row("role", 104), G.CONSUME_TRAIN)                     # 上下文 1：全能
    assert not G.consumable(D, D.row("role", 1), G.CONSUME_TRAIN)                    # 上下文 0：什么都不行
    assert G.consumable(D, D.row("role", 21), G.CONSUME_TRAIN) and not G.consumable(D, D.row("role", 21), G.CONSUME_ADVANCE)
    assert not G.consumable(D, {"_consumeContext": 99}, G.CONSUME_DISBAND)           # 没有这一行：不行


def test_craft_effects_follow_the_same_group_and_the_catalyst_flags():
    base = unit(104)
    assert G.craft_effects(D, base, [unit(104), unit(105), unit(204)]) == ["upgrade", "upgrade"]     # 同角色组（觉醒后的形态也算）
    assert G.craft_effects(D, base, [unit(91), unit(41), unit(21)]) == ["upgrade", "aura"]            # 火焰：战技；水蓝：指挥；紫：都不是
    assert G.craft_effects(D, unit(41), [unit(41)]) == ["aura", "upgrade"]                            # 水蓝训练水蓝：两样都有


def test_bonus_transfers_from_materials_and_rolls_dice_for_the_catalyst_group():
    mine, mats = {2: 10}, [dict(unit(204), bonus={2: 5, 4: 3}), dict(unit(21), bonus={2: 1})]
    before = copy.deepcopy((mine, mats))
    assert G.bonus_after(D, mine, mats, Seq(1)) == {2: 16, 4: 3, 6: 1}
    assert (mine, mats) == before                                                        # 传进来的不被改                # 10 + 5 + 1，再掷骰（第 2 项 = 属性 6）+1
    assert G.bonus_after(D, {}, [unit(204)], Seq()) == {}                                # 什么都没有
    assert G.bonus_after(D, {4: 14}, [dict(unit(204), bonus={4: 9})], Seq()) == {4: 15}  # 超出上限（属性 4 上限 15）的丢掉
    # 骰子不落在已到上限的属性上、也不占次数：属性 2 到顶了，唯一能加的是 6
    assert G.bonus_after(D, {2: 99}, [unit(21)], Seq(0, 0)) == {2: 99, 6: 1}
