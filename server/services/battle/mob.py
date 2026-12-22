"""敌人的能力值。照客户端 RoleData.SetMobRole / SetMobGrow：血条、行动顺序客户端自己按表算，两边要一致。"""
import math

from .damage import ELEMENT
from .single import add, f32, mul

ELEMENT_COLUMNS = ("_earthAdd", "_waterAdd", "_fireAdd", "_windAdd", "_timeAdd", "_spaceAdd", "_mirageAdd")


def attrs(role, lv, element_effect=None):
    """role：role 表的一行；element_effect：role._elementEffect 指的那行（七属性有效率），没有就都是 100。"""
    lv = max(1, int(lv))
    up = lv - 1
    slow = f32(lv ** f32(1.1))
    curve = add(add(mul(lv, 20), f32(lv ** f32(1.8))), 100) if lv <= 25 else add(add(mul(lv, 40), f32(lv ** f32(1.6))), 100)
    hp = add(role["_hp"], mul(role["_hpr"], curve))
    grown = {
        1: hp, 2: hp, 3: role["_ep"], 4: role["_ep"], 5: 0,
        6: add(role["_str"], mul(mul(role["_strr"], lv), 9.15)),
        7: add(role["_def"], mul(role["_defr"], add(add(mul(lv, 3.75), slow), 15))),
        8: add(role["_ats"], mul(role["_atsr"], add(add(mul(lv, 10), slow), 30))),
        9: add(role["_adf"], mul(role["_adfr"], up)),
        10: round(add(role["_spd"], mul(role["_spdr"], up)), 4),
        11: role["_mov"],
        12: add(role["_dex"], mul(role["_dexr"], up)),
        13: add(role["_agl"], mul(role["_aglr"], up)),
        14: role["_rng"],
    }
    out = {k: math.floor(v) for k, v in grown.items()}
    if element_effect:
        out.update({ELEMENT + 1 + i: element_effect[c] for i, c in enumerate(ELEMENT_COLUMNS)})
    return out
