"""强化返还的计算（services/role_return.py）：能不能返还、返还后的形态、五部分退回的礼物盒和角色。手写的小表。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import role_return as R                       # noqa: E402


def role(rid, rarity, rtype=0, element=3, non_regular=False, group=None):
    return {"_id": rid, "_roleGroup": group or rid // 100 * 100 + 1, "_rarity": rarity, "_returnType": rtype, "_element": element,
            "_nonRegular": non_regular, "_orbment": 9}


class Design:
    tables = {
        "role": {r["_id"]: r for r in (role(205, 5), role(206, 6), role(209, 6), role(213, 7), role(309, 6, 1),
                                       role(313, 7, 1), role(418, 8, -1), role(505, 5, non_regular=True),
                                       role(604, 4), role(705, 5, element=0), role(806, 6), role(305, 5, 1), role(207, 6), role(208, 6),
                                       role(212, 7), role(211, 7), role(918, 8), role(905, 5),
                                       role(1105, 5, group=101))},
        "orbment": {9: {"_links": ["0,3,2", "0,6,1", "0,5", "0,4"], "_slotDefaultRanks": [0, 0, 1, 2, 0, 0]}},
        "role_attribute_bonus": {2: dict({"_attrID_%d" % n: 0 for n in range(1, 11)}, _attrID_1=2, _attrID_2=6, _attrID_3=7),
                                 3: dict({"_attrID_%d" % n: 0 for n in range(1, 11)}, _attrID_1=4)},
    }

    def row(self, name, rid):
        return self.tables[name].get(rid)


D = Design()


def unit(rid, level=1, **more):
    return dict({"id": rid, "level": level, "equipment": [510301, 410301], "equipment_lv": [0, 0],
                 "orbment": [0, 0, 0, 1, 2, 0, 0], "crafts": [], "attr_bonus": {}}, **more)


def test_who_can_be_returned_and_what_they_become():
    assert [R.preview(D, unit(i)) is None for i in (418, 505, 604, 999)] == [True] * 4      # ★8、非常规、★4、不存在
    assert R.preview(D, unit(806)) is None                          # 表里没有它的 ★5 形态
    assert R.preview(D, unit(918)) is None                          # ★8 即使 returnType 是 0 也不行
    p = R.preview(D, unit(213, 40))
    assert (p["id"], p["level"], p["cost"]) == (205, 1, 40000)
    assert R.preview(D, unit(205)) == {"id": 205, "level": 1, "cost": 40000, "giftboxes": {}, "roles": {}}


def test_level_and_awakening_refunds():
    gifts = lambda rid, lv: (R.preview(D, unit(rid, lv))["giftboxes"], R.preview(D, unit(rid, lv))["roles"])
    assert gifts(205, 2) == ({100010002: 1}, {}) and gifts(206, 31) == ({100010061: 1}, {})    # ★6 的第一个形态：没有觉醒部分
    assert gifts(209, 35) == ({100010065: 1, 100010113: 1}, {206: 3})                           # 吃了 3 个 ★6
    assert gifts(309, 35) == ({100010065: 1, 100010103: 1}, {})                                 # 用道具觉醒的：不退角色
    assert gifts(213, 1) == ({100013101: 1, 100010132: 1}, {206: 12})
    assert gifts(313, 1) == ({100013101: 1, 100010122: 1}, {306: 5})
    assert gifts(207, 30) == ({100010060: 1, 100010111: 1}, {206: 1}) and gifts(208, 30)[1] == {206: 2}     # 形态 7 起
    assert gifts(212, 1) == ({100013101: 1, 100010131: 1}, {206: 10}) and gifts(211, 1) == ({100013101: 1}, {})  # 形态 12 起
    assert gifts(205, 1) == ({}, {})


def test_equipment_refund_counts_tiers_and_levels():
    p = R.preview(D, unit(205, equipment=[510303, 410301], equipment_lv=[4, 9]))
    assert p["giftboxes"] == {100010200 + 200 + 24 + 1: 1, 100010900 + 200 + 9 + 1: 1}
    assert R.preview(D, unit(705, equipment_lv=[5, 5]))["giftboxes"] == {}                      # 没有属性的角色
    assert R.preview(D, unit(205, equipment=[0, 410301], equipment_lv=[1, 1]))["giftboxes"] == {100010402: 1, 100011102: 1}


def test_craft_refund():
    crafts = [(1, False), (3, False), (2, True), (1, True), (0, True)]
    assert R.preview(D, unit(205, crafts=crafts)) == {"id": 205, "level": 1, "cost": 40000,
                                                     "giftboxes": {100013000: 2, 100012803: 1}, "roles": {201: 3}}
    assert R.preview(D, unit(1105, crafts=[(2, False)])) == {"id": 1105, "level": 1, "cost": 40000,
                                                            "giftboxes": {100012801: 1}, "roles": {101: 1}}    # 退的是角色组号
    p = R.preview(D, unit(309, 30, crafts=crafts))
    assert p["giftboxes"][100012603] == 1 and 100012803 not in p["giftboxes"] and 301 not in p["roles"]


def test_orbment_refund_follows_the_line_shape():
    assert R.orbment_shape(D.row("orbment", 9)) == (2, 2, 1, 1)
    assert R.ORBMENT_SHAPES == {(6,): 0, (5, 1): 10, (4, 2): 20, (3, 3): 30, (4, 1, 1): 40, (3, 2, 1): 50, (2, 2, 2): 60,
                                (3, 1, 1, 1): 70, (2, 2, 1, 1): 80}                 # 客户端的顺序不是按偏移排的，钉住
    # 孔 1、2、5、6 默认没开；孔 3 默认 1 级；孔 4 默认 2 级（强化不退）
    p = R.preview(D, unit(205, orbment=[5, 1, 3, 2, 3, 0, 2]))
    assert p["giftboxes"] == {100011881: 1, 100011882: 1, 100011883: 1,           # 开了 3 个孔（1、2、6）
                             100011981: 1, 100011982: 1, 100011983: 1}           # 强化过 3 个（2、3、6）
    assert R.preview(D, unit(205, orbment=[0, 0, 0, 1, 2, 0, 0]))["giftboxes"] == {}


def test_attribute_bonus_refund():
    p = R.preview(D, unit(205, attr_bonus={2: 10, 6: 5, 4: 7, 9: 50, 7: -3}))
    assert p["giftboxes"] == {100012015: 1, 100012307: 1}                   # 负的加点按 0
    assert R.preview(D, unit(205, attr_bonus={7: 1}))["giftboxes"] == {100012001: 1}
