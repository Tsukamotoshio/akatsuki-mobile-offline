"""持续状态对一次出手的影响：打多少、挡不挡、回多少、延迟多少、还能不能撑一下。纯函数，只读单位身上的状态。

能力值类的增减在 status.CHANGES、SHIFTS，已经算进 unit["attrs"]；这里是要看对手、看招式才知道的。参数的意思照客户端 StatusCaseHandler 的各个类，头一个都是回合数。
同一种里的几个状态相加（自定）。
"""
import math

from . import damage as D
from . import state as S
from .hero import PERCENT

ELEMENT_DEALT = {710: 1, 711: -1}                                  # [_, 对方角色的属性, %]
ELEMENT_TAKEN = {712: 1, 713: -1}                                  # [_, 打过来的角色的属性, %]（「地崩し」等）
HEALED = {714: 1, 715: -1}                                         # 受到的回复 [_, ValueType, 值]
SKILL_TARRY = {1062: 1, 1063: -1}                                  # [_, 招式种类, 招式属性, %]
ANY_TARRY = {1064: 1, 1065: -1}                                    # [_, 招式种类, %]
CAST_TARRY = {1072: 1, 1073: -1}                                   # 咏唱时间 [_, 招式属性, %]
ANY_CAST_TARRY = {1074: 1, 1075: -1}                               # [_, %]
HEALING = {1066: 1, 1067: -1}                                      # 回复别人的量 [_, %]
BY_TYPE, BY_MAX_HP, BY_LOST_HP, OVERCOMING = 1068, 1069, 1070, 1071
# ↑ 总伤害率：[_, 物理 / 魔法, 招式种类, 最小 %, 最大 %]（一律按最小，两者不同的只有 12 行）、[_, HP 上限被状态加了每 a%, 物理 / 魔法, 加 b%]、[_, HP 每少 a%, 物理 / 魔法, 加 b%]、[_, 属性有利时 %]
CRITICAL = 1080                                                    # 暴击伤害 [_, %]
HURT_TO_HP, DAMAGE_TO_HP = 1081, 1082                              # 受到、打出的伤害转成自己的 HP [_, ValueType, 值]
SHIELDS = {768: (False, None), 769: (True, None), 770: (False, False), 771: (True, False), 772: (False, True), 773: (True, True)}      # (反射, 只管魔法 / 物理)
PIERCE = 1090                                                      # 贯穿护盾 [_, 招式种类, %]
INVISIBLE, UNDYING, TAUNT = 1049, 1058, 1088
COUNTED = (*SHIELDS, INVISIBLE, UNDYING, HURT_TO_HP)                          # 按次数用掉的
RETREAT = {1283: 1, 1284: -1}                                       # 撤退的成功率 [_, %]
CASES = (*RETREAT, *ELEMENT_DEALT, *ELEMENT_TAKEN, *HEALED, *SKILL_TARRY, *ANY_TARRY, *CAST_TARRY, *ANY_CAST_TARRY, *HEALING, BY_TYPE, BY_MAX_HP, BY_LOST_HP, OVERCOMING,
         CRITICAL, HURT_TO_HP, DAMAGE_TO_HP, *SHIELDS, PIERCE, INVISIBLE, UNDYING, TAUNT)
HARMFUL = (711, 712, 715, 1062, 1064, 1067, 1072, 1074, 1284, TAUNT)
VALUE_AT = {**dict.fromkeys((*ELEMENT_DEALT, *ELEMENT_TAKEN, *HEALED, *ANY_TARRY, *CAST_TARRY), 2), **dict.fromkeys((*SKILL_TARRY, BY_TYPE), 3),
            **dict.fromkeys((*ANY_CAST_TARRY, *HEALING, *RETREAT, CRITICAL, OVERCOMING), 1)}      # 增减的值在第几个参数；负数是反过来

PHYSICAL, MAGIC, HEAL_ARTS, ARTS_CRITICAL, DRAIN = "physical", "magic", "heal_arts", "arts_critical", "drain"      # unit["traits"]：随机伤害率的上限、回复アーツ、アーツ的暴击率、普攻和战技吸血
ITEM_HEAL, ITEM_RANGE, ITEM_KEPT = "item_heal", "item_range", "item_kept"      # 也在 traits：回復アイテム的 HP 回复量、道具的射程、回復アイテム不消耗的概率
CRAFT, ART, ATTACK = 0, 1, 2                                       # skill._type
PIERCING, IGNORE, FIRM, FEWER, MORE, LEECH, SLOW = "pierce", "ignore", "firm", "fewer", "more", "leech", "slow"      # 触发效果给这一次出手的特性：贯穿 "cases" 里的护盾（有 "domains" 的只管这几种領域）、伤害多 [%]、打掉的血转 [%] 给自己、这一招的加速不给自己、无视 [%] 的减伤、不击退、连击少打 [几下]
PERKS = (PIERCING, IGNORE, FIRM, FEWER, MORE, LEECH, SLOW)
KINDS = {0: (CRAFT, ART, ATTACK), 1: (ATTACK,), 2: (CRAFT,), 3: (ART,), 4: (ATTACK, CRAFT), 5: (ATTACK, ART), 6: (CRAFT, ART)}      # 参数里的招式种类
ELEMENTS = range(8)
TARRY, CAST = 100, 200                                             # 延迟率的两种：出手后、咏唱；加上客户端的键


def of(unit, *cases):
    return [s for s in unit["status"] if s["case"] in cases]


def _total(unit, signs, at, fits=lambda p: True):
    return sum(signs[s["case"]] * s["params"][at] for s in of(unit, *signs) if fits(s["params"]))


def retreat(unit):
    """他撤退时成功率多加多少。"""
    return _total(unit, RETREAT, 1)


def is_magic(skill):
    return skill["_atkType"] != 0


# ---- 伤害 ----
def damage(me, foe, skill, rules, spread=0.0, critical=False, boost=1, luck=0.0, ignore=0, extra=0):
    """D.damage，算上双方的状态。luck：0 到 1，主石英随机加成抽到几成；ignore：无视对方百分之几的减伤；extra：这一次出手另加百分之几。"""
    kinds = (0, 2 if is_magic(skill) else 1)                       # SkillDamageType：0 都算，1 物理，2 魔法
    more = extra + _total(me, ELEMENT_DEALT, 2, lambda p: p[1] == foe["element"])
    more += _total(me, {BY_TYPE: 1}, 3, lambda p: p[1] in kinds and skill["_type"] in KINDS[p[2]])
    more += luck * me["traits"].get(MAGIC if is_magic(skill) else PHYSICAL, 0)
    full = me["attrs"][S.MAX_HP]
    lost, grown = 100 - me["hp"] * 100 / full, full * 100 / me["raw"][S.MAX_HP] - 100
    for case, percent in ((BY_LOST_HP, lost), (BY_MAX_HP, max(0, grown))):
        more += sum(percent / s["params"][1] * s["params"][3] for s in of(me, case) if s["params"][1] and s["params"][2] in kinds)
    if D.affinity(me["element"], foe["element"]) > 0:
        more += _total(me, {OVERCOMING: 1}, 1)
    taken = _total(foe, ELEMENT_TAKEN, 2, lambda p: p[1] == me["element"])
    return D.damage(me, foe, skill, rules, spread, critical, boost, more=more, taken=taken, sharp=_total(me, {CRITICAL: 1}, 1), ignore=ignore)


def shield(unit, magic):
    """挡得住这一下的状态，没有是 None。"""
    return next((s for s in of(unit, *SHIELDS) if SHIELDS[s["case"]][1] in (None, magic)), None)


def among(status, marks):
    """护盾在不在「シールド、水/火の領域」这样列出来的里面；没列的是都算。"""
    return marks is None or status.get("domain", "") in marks


def reflects(status):
    return SHIELDS[status["case"]][0]


def piercing(me, skill):
    """这一招贯穿护盾的概率：身上的状态和招式自带的。"""
    found = [s["params"] for s in (*of(me, PIERCE), *(a for a in skill["adds"] if a["case"] == PIERCE))]
    return sum(p[2] for p in found if skill["_type"] in KINDS[p[1]])


def converted(unit, case, amount):
    """伤害转成的 HP。"""
    return sum(math.floor(amount * s["params"][2] / 100) if s["params"][1] == PERCENT else s["params"][2] for s in of(unit, case)) if amount > 0 else 0


# ---- 回复 ----
def received(unit, amount):
    """unit 实际收到的回复量。"""
    percent = _total(unit, HEALED, 2, lambda p: p[1] == PERCENT)
    return max(0, math.floor(amount * max(0, 100 + percent) / 100) + _total(unit, HEALED, 2, lambda p: p[1] != PERCENT))


def heal(me, ally, skill, rules):
    more = _total(me, HEALING, 1) + (me["traits"].get(HEAL_ARTS, 0) if skill["_type"] == ART else 0)
    return received(ally, math.floor(D.heal(me, skill, rules) * max(0, 100 + more) / 100))


# ---- 延迟 ----
def rates(unit):
    """{TARRY + 招式种类 × 10 + 属性 或 CAST + 属性: 延迟率}，100 的不列。后面的数就是客户端 SkillTarryChange、SpellingTarryChange 的键。"""
    out = {}
    if not of(unit, *SKILL_TARRY, *ANY_TARRY, *CAST_TARRY, *ANY_CAST_TARRY):
        return out
    for element in ELEMENTS:
        for kind in KINDS[0]:
            out[TARRY + kind * 10 + element] = 100 + _total(unit, SKILL_TARRY, 3, lambda p: kind in KINDS[p[1]] and p[2] == element) + _total(unit, ANY_TARRY, 2, lambda p: kind in KINDS[p[1]])
        out[CAST + element] = 100 + _total(unit, CAST_TARRY, 2, lambda p: p[1] == element) + _total(unit, ANY_CAST_TARRY, 1)
    return {k: max(0, rate) for k, rate in out.items() if rate != 100}


def tarry(unit, skill):
    """出手后的延迟。用客户端手里的延迟率（unit["rates"]），行动条两边各算一份。"""
    return skill["_delay"] * unit["rates"].get(TARRY + skill["_type"] * 10 + skill["_element"], 100) // 100


def cast_tarry(unit, skill):
    return skill["_spellDelay"] * unit["rates"].get(CAST + skill["_element"], 100) // 100
