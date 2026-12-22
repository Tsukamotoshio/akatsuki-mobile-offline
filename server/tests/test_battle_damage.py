"""伤害、命中、回复和敌人能力值（services/battle/damage、mob）。不依赖游戏数据。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import damage as D                     # noqa: E402
from server.services.battle import mob as M                        # noqa: E402

RULES = {"attack": 2.5, "defense": 1.25, "spread": 0.1, "critical": 1.5, "critical_value": 0.5, "advantage": 1.34, "disadvantage": 0.66, "heal": 1.0, "hit": 1.0}


def who(element=0, **attrs):
    names = {"str": D.STR, "dfn": D.DEF, "ats": D.ATS, "adf": D.ADF, "dex": D.DEX, "agl": D.AGL}
    return {"element": element, "attrs": {names[k] if k in names else int(k[1:]): v for k, v in attrs.items()}}


def skill(power=100, atk=0, dfn=1, element=0, hit=0):
    return {"_power": power, "_atkType": atk, "_defType": dfn, "_element": element, "_hit": hit}


def test_rules_file_is_complete():
    assert D.load().keys() == RULES.keys()


def test_base_damage():
    foe = who(dfn=40, adf=80)
    assert D.damage(who(str=100, ats=200), foe, skill(), RULES) == 200                  # 250 − 50
    assert D.damage(who(str=100, ats=200), foe, skill(150, 1, 2), RULES) == 600         # (500 − 100) × 1.5
    assert D.damage(who(str=100), foe, skill(), RULES, spread=1) == 220
    assert D.damage(who(str=10), foe, skill(), RULES) == 1                              # 破不了防也有 1
    assert D.damage(who(str=100), foe, skill(dfn=0), RULES) == 200                      # 表里没写防御类型：物理看 DEF


def test_affinity_circle():
    assert [D.affinity(1, e) for e in range(8)] == [0, 0, 1, 0, -1, 0, 0, 0]
    assert [D.affinity(5, e) for e in range(8)] == [0, 0, 0, 0, 0, 0, 1, -1]
    assert D.affinity(0, 0) == 0
    foe = who(2, dfn=0)
    assert D.damage(who(1, str=100), foe, skill(), RULES) == 335 and D.damage(who(3, str=100), foe, skill(), RULES) == 165


def test_element_only_affects_elemental_skills():
    foe = who(dfn=0, a53=50)
    assert D.damage(who(str=100), foe, skill(element=3), RULES) == 125
    assert D.damage(who(str=100), foe, skill(), RULES) == D.damage(who(str=100), foe, skill(element=1), RULES) == 250


def test_critical_and_final_zones():
    me, foe = who(str=100, a20=10, a21=40, a24=120, a25=5), who(dfn=0, a26=50, a27=3)
    assert D.damage(me, foe, skill(), RULES) == 149                                     # (250 × 1.2 + 5) × 0.5 − 3 = 149.5
    assert D.damage(me, foe, skill(), RULES, critical=True) == 224                      # (250 × 1.5 × 1.2 + 5) × 0.5 − 3 = 224.5
    assert D.critical_rate(who(a19=5, a20=20, a21=30), RULES) == 45                    # 5 + 20 × 0.5 + 30
    assert D.critical_rate(who(a19=130), RULES) == 100 and D.critical_rate(who(a19=5, a20=-300), RULES) == 0


def test_hit_rate():
    me, foe = who(dex=18), who(agl=43)
    assert D.hit_rate(me, foe, skill(), RULES) == 75
    assert D.hit_rate(me, who(agl=8), skill(), RULES) == 100
    assert D.hit_rate(who(dex=18, a15=5, a16=10), who(agl=43, a17=2, a18=3), skill(), RULES) == 85
    assert D.hit_rate(me, foe, skill(hit=100), RULES) == 100       # アーツ、S クラフト
    assert D.hit_rate(who(dex=0), who(agl=150), skill(), RULES) == 0


@pytest.mark.parametrize("atk, expected", [(0, 60), (1, 90)])
def test_heal(atk, expected):
    assert D.heal(who(str=40, ats=60), skill(150, atk), RULES) == expected


def test_mob_attrs():
    row = {"_hp": 100.0, "_hpr": 1.0, "_ep": 50, "_str": 10.0, "_strr": 1.0, "_def": 5.0, "_defr": 1.0, "_ats": 1.0, "_atsr": 0.5, "_adf": 2.0, "_adfr": 1.5,
           "_spd": 9.7, "_spdr": 0.1, "_mov": 4, "_dex": 6.0, "_dexr": 0.1, "_agl": 7.0, "_aglr": 0.0, "_rng": 1}
    a = M.attrs(row, 1)
    assert (a[2], a[6], a[7], a[8], a[9], a[10], a[12]) == (221, 19, 24, 21, 2, 9, 6)
    assert M.attrs(row, 4)[10] == 10                               # 9.7 + 3 × 0.1，浮点误差不能把它算成 9
    assert M.attrs(row, 30)[2] == int(100 + 30 ** 1.6 + 1300)       # 25 级以后换一条曲线
    effect = dict(zip(M.ELEMENT_COLUMNS, (150, 50, 60, 100, 125, 125, 125)))
    assert [M.attrs(row, 1, effect)[50 + e] for e in range(1, 8)] == [150, 50, 60, 100, 125, 125, 125]
