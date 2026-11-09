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


# ---- 装備強化 ----
T, M, M2, JUNK = 410000, 400000, 400001, 900
ENH_TABLES = {
    "item": {T: {"_enhancedItem": T}, M: {"_enhancedItem": M}, M2: {"_enhancedItem": M}, JUNK: {"_enhancedItem": 0}},
    "enhanced_item": {T: {"_levelGroup": 1001, "_upgradePrice": 200011, "_expGroup": 101, "_nextItem": 0},
                      M: {"_levelGroup": 1001, "_upgradePrice": 200011, "_expGroup": 0, "_nextItem": 0}},
    "level": {1001: {"_lvMin": 0, "_lvMax": 3, "_ivalIdStart": 10001, "_ivalIdEnd": 10004}},
    "level_ival": {10001: {"_xpCap": 100, "_lvAutoUpdate": True}, 10002: {"_xpCap": 200, "_lvAutoUpdate": True},
                   10003: {"_xpCap": 300, "_lvAutoUpdate": True}, 10004: {"_xpCap": 999999, "_lvAutoUpdate": True}},
    "item_exp": {1: {"_group": 0, "_lv": 0, "_exp": 150}, 2: {"_group": 0, "_lv": 1, "_exp": 3},
                 3: {"_group": 0, "_lv": 2, "_exp": 100000}, 4: {"_group": 0, "_lv": 3, "_exp": 100}},
    "cost": {200011: {"_currType": [16], "_currAmount": [1000], "_itemId": [75201], "_itemAmount": [3]},
             200012: {"_currType": [16], "_currAmount": [2000], "_itemId": [], "_itemAmount": []},
             200013: {"_currType": [16], "_currAmount": [3000], "_itemId": [], "_itemAmount": []}},
}


class EnhDesign:
    def table(self, name):
        return ENH_TABLES[name]


X = E.Enhance(EnhDesign())


def test_enhance_cost_per_level_touched():
    # lv0 xp0 吃 150：lv0 整级（占比 1）+ lv1 的 50/200（0.25）
    assert X.plan(T, 0, 0, [(M, 0)]) == (E.OK, {16: 1000 + 500}, {75201: 3}, 1, 50)


def test_enhance_cost_rounds_up_and_at_least_one():
    # 同一级里吃 3：占比 0.03 → ミラ 30，素材 0.09 → 记 1
    assert X.plan(T, 0, 10, [(M, 1)]) == (E.OK, {16: 30}, {75201: 1}, 0, 13)
    # 占比 round(100/300, 4) = 0.3333 → 3000 × 0.3333 = 999.9 → 1000
    assert X.plan(T, 2, 0, [(M2, 3)]) == (E.OK, {16: 1000}, {}, 2, 100)
    assert X._new_lv(3, {0: 100, 1: 200, 2: 300, 3: 0}, {i: True for i in range(4)}, 2, 200, 100) == (3, 0)


def test_enhance_max_level_and_waste():
    err, curr, _, lv, xp = X.plan(T, 0, 0, [(M, 2)])                         # 经验远超满级：升到 lvMax，多的作废
    assert (err, lv, xp) == (E.OK, 3, 0) and curr == {16: 1000 + 2000 + 3000}
    assert X.plan(T, 3, 0, [(M, 0)])[0] == E.MAX_RANK


def test_enhance_rejects_bad_input():
    assert X.plan(T, 0, 0, [])[0] == E.FAIL                                   # 没有素材
    assert X.plan(T, 0, 0, [(JUNK, 0)])[0] == E.FAIL                          # 不能当素材的
    assert X.plan(T, 0, 0, [(M, 7)])[0] == E.FAIL                             # 经验表没有这一级
    assert X.plan(JUNK, 0, 0, [(M, 0)])[0] == E.FAIL                          # 目标不能强化


class EnhConn:
    def __init__(self, mira, items):
        self.state, self.pushed = {"currencies": {"16": mira}, "items": items, "item_slot_next": 20}, []

    def push(self, index, **kw):
        self.pushed.append((index, kw.get("uint32")))


def test_enhance_bridge_all_or_nothing():
    """桥层：校验不过什么也不扣；过了一次扣齐货币、费用物品、素材，写目标等级，回 98 [0, 0, 升级]。"""
    try:
        from server import legacy_bridge as B
        import equip as EQ
        import quests as Q
    except Exception as e:                                         # CI 没有旧实现的运行数据
        import pytest
        pytest.skip("旧实现导入失败：%r" % e)
    keep = (EQ._enhance, EQ._level_group, EQ._lv_limits, Q.persist)
    try:
        saved = []
        Q.persist = lambda conn: saved.append(1)
        B.install_enhance(EnhDesign())
        items = lambda: {str(T): {"a": 1, "slot": 1, "bp": 2}, str(M): {"a": 1, "slot": 2, "bp": 2},
                         "75201": {"a": 2, "slot": 3, "bp": 2}}
        req = lambda c, *uids: EQ._enhance(c, [[97], [0, 1]], [[7]], [], [["", *uids]])
        c = EnhConn(5000, items())                                 # 费用物品要 3 个，只有 2 个
        req(c, "item-1", "item-2")
        assert c.state["items"] == items() and c.state["currencies"]["16"] == 5000 and not saved
        assert c.pushed[-1][1] == [[98], [0, E.NO_ITEMS, 0]]
        c = EnhConn(5000, items())
        for bad in (("item-1", "item-1"), ("item-1", "item-2", "item-2"), ("item-1", "item-9"), ("item-9", "item-2")):
            req(c, *bad)                                           # 素材是目标自己 / 重复 / 不存在；目标不存在
            assert c.pushed[-1][1] == [[98], [0, E.FAIL, 0]]
        c.state["items"]["75201"]["a"] = 3
        c.state["currencies"]["16"] = 1499
        req(c, "item-1", "item-2")
        assert c.pushed[-1][1] == [[98], [0, E.NO_CURRENCY, 0]] and not saved
        c.state["currencies"]["16"] = 1500
        req(c, "item-1", "item-2")
        assert c.pushed[-1][1] == [[98], [0, E.OK, 1]] and saved == [1]
        assert set(c.state["items"]) == {str(T)} and c.state["currencies"]["16"][0] == 0
        assert c.state["items"][str(T)]["attr"]["enhancement"]["level"] == {"id": 1001, "lv": 1, "xp": 50}
        req(c, "item-1", "item-2")                                 # 连点：素材已经没了
        assert c.pushed[-1][1] == [[98], [0, E.FAIL, 0]] and saved == [1]
        # 旧代码任务同步时按等级表"规范化"强化等级：要读手游表，不能把强化结果按 PC 上限改掉（审查发现）
        assert EQ._lv_limits(T) == (3, {"0": 100, "1": 200, "2": 300, "3": 0}) and EQ._level_group(T) == 1001
        assert EQ._normalize_level_pair(T, 1, 50) == (1, 50) and EQ._normalize_level_pair(T, 0, 250) == (1, 150)
        assert EQ._lv_limits(JUNK) == (0, {}) and EQ._normalize_level_pair(JUNK, 2, 7) == (2, 7)
        c.state["items"][str(M)] = {"a": 1, "slot": 5, "bp": 2}
        EQ._enhance(c, [[97], [1, 1]], [[7]], [], [["", "item-1", "item-5"]])   # 石英强化（transmuteType 1）还没接
        assert c.pushed[-1][1] == [[98], [0, E.FAIL, 0]] and str(M) in c.state["items"]
    finally:
        EQ._enhance, EQ._level_group, EQ._lv_limits, Q.persist = keep
