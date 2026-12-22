"""我方能力值（services/battle/hero）。表是手写的，不依赖游戏数据。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import hero as H                       # noqa: E402

ROLE = {"_id": 1, "_rarity": 1, "_levelGroup": 9, "_hp": 100.0, "_hpr": 0.5, "_ep": 80, "_str": 30.0, "_strr": 0.7, "_def": 40.0, "_defr": 1.0,
        "_ats": 20.0, "_atsr": 1.0, "_adf": 20.0, "_adfr": 1.0, "_spd": 15.0, "_spdr": 0.1, "_mov": 4, "_dex": 15.0, "_dexr": 0.0,
        "_agl": 6.0, "_aglr": 0.0, "_rng": 1, "_orbment": 1, "_avatarId": 7, "_avatarBonus": 1, "_masterWeapon": 4, "_masterArmor": 0,
        "_elementEffect": 0}


def gear(eid, main, sub, attrs, init, grow=None, kinds=None):
    return {"_id": eid, "_mainType": main, "_subType": sub, "_attrs": attrs, "_valueTypes": kinds or [0] * len(attrs),
            "_initValue": init, "_growValue": grow or [0.0] * len(attrs), "_wCritical": 4 if eid == 50 else 0}


def quartz(attr, kind, value):
    return {"_attrIds": [attr, 0], "_attrValueTypes": [kind, 0], "_attrValues": [value, 0], "_attrGrowValues": [0, 0]}


class Design:
    def __init__(self, **role):
        self.tables = {
            "role": {1: {**ROLE, **role}},
            "level": {9: {"_lvMin": 1}, 8: {"_lvMin": 1}},
            "orbment": {1: {"_slotEpsOnUnlock": [0, 10, 7, 0, 0, 0], "_slotEpsOnUpgrade": ["37", "20,30", "50", "1", "1", "1"]}},
            "attribute_up": {1: {"_attrs": [6], "_valueTypes": [2], "_initValue": [0], "_growValue": [2.0]}},
            "role_attribute_bonus_rule": {3: {"_attrID": 6, "_indicateValue": 5}},
            "equipment": {50: gear(50, 1, 0, [6, 6, 0], [10, 3, 9], [1.5, 0.0, 0.0]), 40: gear(40, 2, 0, [2], [30]),
                          60: gear(60, 1, 4, [6], [10], [1.0]), 61: gear(61, 1, 5, [6], [10], [1.0]), 62: gear(62, 4, 5, [6, 16], [10, 4])},
            "item": {160: {"_param1": 60}, 161: {"_param1": 61}, 162: {"_param1": 62}, 200: {"_param1": 300}, 201: {"_param1": 301}},
            "quartz": {300: quartz(10, 2, 10), 301: quartz(4, 1, 12)},
            "kizuna_base_addition": {1: {"_roleScore": 500, "_addPercent": 1.0}, 2: {"_roleScore": 1000, "_addPercent": 2.0}},
            "element_effect": {5: {"_earthAdd": 50, "_waterAdd": 100, "_fireAdd": 100, "_windAdd": 100, "_timeAdd": 100, "_spaceAdd": 100, "_mirageAdd": 100}},
        }

    def table(self, name):
        return self.tables[name]

    def row(self, name, rid):
        return self.tables[name].get(rid)


def data(**extra):
    return {"id": 1, "level": 11, "equipment": [0, 0, 0], "equipment_lv": [0, 0, 0], "orbment": [0] * 7, "quartz": [0] * 7, **extra}


def attrs(d=None, plate=None, **extra):
    return H.Heroes(d or Design()).sheet(data(**extra), plate).attrs


def worn(iid, lv=1, extra=None):
    out = {"iid": iid, "attrs": {"enhancement": {"level": {"id": 8, "lv": lv}}}}
    if extra:
        out["attrs"]["eq_extra_attr"] = {"attrs": {"0": extra}}
    return out


def test_growth():
    a = attrs()
    assert (a[1], a[2], a[3], a[4], a[5]) == (225, 225, 80, 80, 0)                      # 100 + 10 × 0.5 × 25
    assert [a[k] for k in range(6, 15)] == [37, 50, 30, 30, 16, 4, 15, 6, 1]
    assert a[51] == 100 and attrs(Design(_elementEffect=5))[51] == 50


def test_rarity_zero_does_not_grow():
    a = attrs(Design(_rarity=0))
    assert (a[2], a[6]) == (100, 30)


def test_growth_rounds_like_the_client():
    """20 + 10 × 0.7 双精度是 26.99999，客户端的单精度正好是 27。"""
    grow = H.f32(0.7)
    assert 20 + 10 * grow < 27 and attrs(Design(_str=20.0, _strr=grow))[6] == 27


def test_orbment_ep():
    assert attrs(orbment=[0, 1, 3, 2, 0, 0, 0])[4] == 80 + 0 + (10 + 20 + 30) + (7 + 50)
    assert attrs(orbment=[0, 1, 0, 0, 0, 0, 0])[3] == 80


def test_flat_bonuses():
    assert attrs(attr_bonus={"6": 4})[6] == 37 + 20
    assert attrs(equipment=[50, 40, 0], equipment_lv=[3, 0, 0])[6] == 37 + 14 + 3       # 同一属性两列先加：⌊10 + 4.5⌋ + 3
    a = attrs(equipment=[50, 40, 0])
    assert (a[1], a[2]) == (255, 255)                                                   # 上限加多少，当前值也加多少
    a = attrs(quartz=[0, 201, 0, 0, 0, 0, 0])
    assert (a[3], a[4]) == (92, 92)


def test_weapon_critical_rate():
    assert attrs(equipment=[50, 40, 0])[21] == 4 and 21 not in attrs()


def test_percent_uses_the_grown_base():
    a = attrs(avatar={"7": 5}, attr_bonus={"6": 4})
    assert a[6] == 41 + 20                                                              # ⌈37 × 1.1⌉，再加点数
    assert attrs(quartz=[0, 200, 0, 0, 0, 0, 0])[10] == 18                              # ⌈16 + 1.6⌉


def test_worn_equipment():
    assert attrs(equipment_item={"1": worn(160, 6)})[6] == 37 + 15
    assert attrs(equipment_item={"1": worn(161, 6)})[6] == 37 + 11                      # 系统不合：15 × 0.7 = 10.5 进一
    a = attrs(equipment_item={"4": worn(162, 1, {"id": 19, "value_type": 1, "value": 5})})
    assert (a[6], a[16], a[19]) == (47, 4, 5)                                           # 饰品不看系统；命中率、暴击率从默认值加起


def test_star_plate_and_kizuna():
    assert attrs(plate={"0": {"id": 8, "value_type": 1, "value": 9}})[8] == 39
    a = attrs(kizuna_members_score=[499, 999, 5000])                                    # 0 + 1 + 2 = 3%
    assert [a[k] for k in (6, 7, 8, 9)] == [39, 52, 31, 31]


def test_floor_values():
    assert attrs(plate={"0": {"id": 10, "value_type": 1, "value": -99}, "1": {"id": 15, "value_type": 1, "value": -5}})[10] == 1
    assert attrs(plate={"1": {"id": 15, "value_type": 1, "value": -5}})[15] == -5
