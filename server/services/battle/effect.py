"""当场结算的附加效果：HP / EP / CP 增减、吸收、复活、固定伤害。纯函数，直接改单位，返回实际变化。

参数是 [ValueType, 值]，百分比按上限算（说明「最大HP30%分のダメージ」）；吸收 HP 的百分比按打掉的血算。延迟和即死在 turn.py，击退在 ground.py。
"""
import math

from . import damage as D
from . import modifier as M
from . import state as S
from .hero import PERCENT

GAIN_HP, LOSE_HP, GAIN_EP, LOSE_EP, GAIN_CP, LOSE_CP, GAIN_DELAY, LOSE_DELAY = range(256, 264)
DEATH, REVIVE, FIXED, DRAIN_HP, DRAIN_EP, DRAIN_CP, OBSERVE = 1056, 1057, 1078, 1085, 1086, 1087, 1285
RESOURCES = {GAIN_HP: ("hp", 1), LOSE_HP: ("hp", -1), GAIN_EP: ("ep", 1), LOSE_EP: ("ep", -1), GAIN_CP: ("cp", 1), LOSE_CP: ("cp", -1)}
DRAINS = {DRAIN_HP: "hp", DRAIN_EP: "ep", DRAIN_CP: "cp"}
PLAIN_EXTRA, STRIP = -6, -7                                         # 只在免疫（status 的 "blocks"）里用：按普攻算的追加伤害、解除「戦闘不能回避」
EXTRA, STRIKE_CP, RENEW, DISPEL, SEPITH = -1, -2, -3, -4, -5                                              # 自己编的，表里没有：触发的追加伤害 [属性（0：按普攻算）, %, 几下, 每下扣对方多少 CP, 招式属性（0：照普攻的）, 最多几个人]；自己按这次打出几下得 CP []；"of" 那个状态和跟着它的，从头算 [几回合]（没有的就照施加的人身上那份传过去）、解除 []
DELAYS = (GAIN_DELAY, LOSE_DELAY)
GAINS = (GAIN_HP, GAIN_EP, GAIN_CP)
LOSSES = (LOSE_HP, LOSE_EP, LOSE_CP)
INSTANT = (*RESOURCES, *DELAYS, DEATH, REVIVE, FIXED, *DRAINS, OBSERVE, EXTRA, STRIKE_CP, RENEW, DISPEL, SEPITH)


def amount(unit, key, kind, value):
    limit = {"hp": unit["attrs"][S.MAX_HP], "ep": unit["attrs"][S.MAX_EP], "cp": S.MAX_CP}[key]
    return math.floor(limit * value / 100 if kind == PERCENT else value)          # 加成过的点数会带小数，客户端只认整数


def resource(unit, add, spare=False):
    """spare：扣 HP 时留 1（自己人的代价）。"""
    key, sign = RESOURCES[add["case"]]
    change = sign * amount(unit, key, *add["params"][:2])
    if add["case"] == GAIN_HP:
        change = M.received(unit, change)
    if spare and key == "hp":
        change = max(change, 1 - unit["hp"])
    return S.change(unit, **{key: change})


def revive(unit, add):
    """倒下的起来（至少 1 HP），还站着的就只是回复。参数三对：HP、EP、CP。"""
    p = add["params"]
    gains = {key: amount(unit, key, *p[i:i + 2]) for i, key in ((0, "hp"), (2, "ep"), (4, "cp"))}
    if unit["hp"] <= 0:
        gains["hp"] = max(1, gains["hp"])
    return S.change(unit, **gains)


def fixed(me, add):
    """[属性, 百分比]：不看防御和减伤。"""
    attr, percent = add["params"][:2]
    return max(1, math.floor(D.value(me["attrs"], attr) * percent / 100))


def drain(me, foes, adds, dealt):
    """打完以后吸收：HP 按总共打掉的血，EP、CP 对方每人扣、自己加一份。dealt：打掉的血。返回自己的变化。"""
    gains = {"hp": 0, "ep": 0, "cp": 0}
    for add in adds:
        key = DRAINS.get(add["case"])
        if key == "hp":
            kind, value = add["params"][:2]
            gains["hp"] += math.floor(dealt * value / 100) if kind == PERCENT else value
        elif key:
            value = amount(me, key, *add["params"][:2])
            gains[key] += value
            for foe in foes:
                S.change(foe, **{key: -value})
    return S.change(me, **gains)


def healing(me, ally, skill, rules):
    """这一招能给他回多少血，自动战斗用。倒下的算能救起来（救人优先）。"""
    adds = {a["case"]: a for a in skill["adds"]}
    limit = ally["attrs"][S.MAX_HP]
    if ally["hp"] <= 0:
        return limit if REVIVE in adds else 0
    total = M.heal(me, ally, skill, rules) if skill["_power"] else 0
    total += M.received(ally, sum(amount(ally, "hp", *adds[case]["params"][:2]) for case in (GAIN_HP, REVIVE) if case in adds))
    return min(limit - ally["hp"], total)
