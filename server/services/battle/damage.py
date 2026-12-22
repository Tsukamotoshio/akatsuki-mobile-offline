"""一次攻击打中没有、打多少。纯函数；系数在 rules/battle.json，每条带出处。

区内相加、区间相乘（wiki 没有定论，自定）。能力值已经算进装备和增减，这里只管一次结算：
  （攻击 × 2.5 − 防御 × 1.25）× 威力 × 属性有效率 × 随机 × 暴击 × 属性相性 × 总伤害率 × 被伤害率 + 总伤害点 → 减免率、减免点
暴击的三个属性按文本 2001519–2001521：19 基础暴击率、20 暴击值、21 暴击率，都只管会不会暴击；暴击伤害的增减来自状态。
"""
import json
import math
import os

STR, DEF, ATS, ADF, DEX, AGL = 6, 7, 8, 9, 12, 13                  # RoleAttribute
HIT, HIT_RATE, MISS, MISS_RATE = 15, 16, 17, 18
CRITICAL, CRITICAL_VALUE, CRITICAL_RATE = 19, 20, 21
DAMAGE_RATE, DAMAGE_POINT, REDUCE_RATE, REDUCE_POINT = 24, 25, 26, 27
EP_COST, CP_COST, CP_COST_POINT = 40, 48, 49                       # 41–47：七属性アーツ各自的 EP 消耗率
ELEMENT = 50                                                       # 51–57：七属性各自的有效率
DEFAULTS = {**{a: 0 for a in range(15, 28)}, DAMAGE_RATE: 100, CP_COST: 100, CP_COST_POINT: 0, **{base + e: 100 for base in (EP_COST, ELEMENT) for e in range(1, 8)}}
BEATS = {1: 2, 2: 3, 3: 4, 4: 1, 5: 6, 6: 7, 7: 5}                 # 地→水→火→風→地、時→空→幻→時（文本 4114）；0 無 没有相性
DEF_BY_TYPE = {1: DEF, 2: ADF}                                     # skill._defType

RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "rules", "battle.json")


def load(path=RULES_PATH):
    """rules/battle.json → {名字: 系数}。"""
    with open(path, encoding="utf-8") as f:
        return {k: v["value"] for k, v in json.load(f).items() if not k.startswith("_")}


def value(attrs, attr):
    return attrs.get(attr, DEFAULTS.get(attr, 0))


def affinity(attacker, defender):
    """角色属性之间：1 有利、-1 不利、0 无关。"""
    return 1 if BEATS.get(attacker) == defender else -1 if BEATS.get(defender) == attacker else 0


def hit_rate(attacker, defender, skill, rules):
    """命中率（百分比）。技能的 _hit 是额外加的：普攻和大多数攻击クラフト是 0，アーツ、S クラフト是 100（wiki：必中）。"""
    a, d = attacker["attrs"], defender["attrs"]
    gap = value(a, DEX) + value(a, HIT) - value(d, AGL) - value(d, MISS)
    return max(0, min(100, 100 + skill["_hit"] + gap * rules["hit"] + value(a, HIT_RATE) - value(d, MISS_RATE)))


def critical_rate(attacker, rules):
    a = attacker["attrs"]
    return max(0, min(100, value(a, CRITICAL) + value(a, CRITICAL_RATE) + value(a, CRITICAL_VALUE) * rules["critical_value"]))


def damage(attacker, defender, skill, rules, spread=0.0, critical=False, boost=1, more=0, taken=0, sharp=0, ignore=0):
    """打中后的伤害（至少 1）。spread：−1 到 1 的随机数；boost：基本伤害的倍率（满 CP 的 S クラフト）；more、taken、sharp：看对手和招式才知道的总伤害率、被伤害率、暴击伤害增减（%，见 modifier.damage）；ignore：无视对方减免率的百分之几。attacker / defender：{"attrs", "element"}。"""
    a, d = attacker["attrs"], defender["attrs"]
    physical = skill["_atkType"] == 0
    base = value(a, STR if physical else ATS) * rules["attack"] - value(d, DEF_BY_TYPE.get(skill["_defType"], DEF if physical else ADF)) * rules["defense"]
    out = max(0, base) * skill["_power"] / 100 * boost * (1 + spread * rules["spread"])
    if skill["_element"]:
        out *= value(d, ELEMENT + skill["_element"]) / 100
    if critical:
        out *= max(1, rules["critical"] + sharp / 100)
    out *= {1: rules["advantage"], -1: rules["disadvantage"], 0: 1}[affinity(attacker["element"], defender["element"])]
    out = out * max(0, value(a, DAMAGE_RATE) + more) / 100 * max(0, 100 + taken) / 100 + value(a, DAMAGE_POINT)
    reduced = value(d, REDUCE_RATE)
    out = out * max(0, 100 - reduced * (100 - min(100, ignore) if reduced > 0 else 100) / 100) / 100 - value(d, REDUCE_POINT)
    return max(1, math.floor(out))


def heal(caster, skill, rules):
    return math.floor(value(caster["attrs"], STR if skill["_atkType"] == 0 else ATS) * skill["_power"] / 100 * rules["heal"])
