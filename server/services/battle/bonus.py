"""AT 奖励：行动条上的几格，跟位置不跟人——轮到谁行动就归谁，一手用掉一格。纯函数。

at_bonus 表只有图标和数字，效果照文本 4084、4086：轮到时回 HP / EP / CP；这一手 Rush（不推迟，再动一次）、即死、Critical（攻击、回复 1.5 倍）、Guard（打出去的伤害都被挡住）。
自定：Critical 管这一手的招式给的回复（带复活），不管触发效果给的；Guard 和护盾一样，没有伤害的招式、触发效果扣的 HP 和即死不挡，触发的追加伤害也挡。
セピス 那种表里一行都没有。哪种多久出现一次查不到，在 rules/battle.json 的 at_bonus。
"""
from . import effect as E
from . import status as ST

NONE, HEAL, DEATH, CRITICAL, GUARD, RUSH = 0, 1, 11, 12, 13, 21    # ATBonusCase
SLOTS = 4
EMPTY = {"id": 2, "case": NONE}                                    # 空的一格
SHOWN = {(1101, 10): 901, (1101, 50): 902, (1102, 10): 903, (1102, 50): 904, (1103, 10): 905, (1103, 50): 906}      # (图标, 数字) → status 表里的回复和光效


def pool(design, rules):
    """这场战斗会出现的 [{"id", "case", "weight", "add"：回复的那一项}]。"""
    out = []
    for bid, weight in rules["at_bonus"]:
        row = design.row("at_bonus", bid)
        shown = design.row("status", SHOWN[row["_icon"], row["_num"]]) if row["_case"] == HEAL else None
        add = {"id": shown["_id"], "case": shown["_case"], "params": list(shown["_caseParams"])} if shown else None
        out.append({"id": bid, "case": row["_case"], "weight": weight, "add": add})
    return out


def roll(slots, rng):
    return rng.choices(slots, [x["weight"] for x in slots])[0] if slots else EMPTY


def payload(slot):
    """on_turn_start：轮到时就用掉，图标跟着消失。"""
    return {"id": slot["id"], "on_turn_start": slot["case"] == HEAL}


def gain(unit, slot):
    """轮到的人得到的回复，记成 attackees_info 的一项（没写跳字）和变化。光效的状态只演，不进状态池，这一手结束要收掉（glow）。"""
    return {"is_hit": True, "status": [{"status_change": ST.ADDED, "status": _glow(slot["add"])}]}, E.resource(unit, slot["add"])


def wasted(unit, slot):
    """计分战斗里的敌人回不到 HP（自定）：分数是掉的血，BOSS 踩一格 10% 就抹掉 220 万。"""
    return "full" in unit and slot["add"]["case"] == E.GAIN_HP


def spent(unit, slot):
    """回复用掉以后的那一格。"""
    return {**EMPTY, "glow": [unit["order"], {"status_change": ST.REMOVED, "status": _glow(slot["add"])}]}


def _glow(add):
    return ST.shown({**add, "tick": 0, "used": 0})


def raised(add, more):
    """回复的数字乘上 more。"""
    return {**add, "params": [add["params"][0], add["params"][1] * more, *add["params"][2:]]}
