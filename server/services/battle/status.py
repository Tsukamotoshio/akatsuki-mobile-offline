"""状态：技能附加了什么、中不中、能力值怎么变、不能做什么、回合怎么数。纯函数。

单位身上的状态 = {"id"（status 表）, "case"（StatusCase）, "params"（6 个数，头一个是回合数，0 不限）, "tick"（过了几回合）}，放在 unit["status"]。
能力值：unit["raw"] 是没有状态时的，unit["bare"] 是没算装备的（百分比按它算），unit["attrs"] 是算进状态后的，状态一变就重算。
做了能力值增减、AILMENTS 里的异常和它们的解除；当场结算的效果（effect.INSTANT）也从 adds 列出，由 turn.py 结算；别的 StatusCase 不附加（W3b）。
"""
import functools
import math
import re

from . import damage as D
from . import effect as E
from . import state as S
from .hero import MINIMUM, PERCENT, POINT

APPEND, REMOVE, TICK = 513, 514, 515                               # C_STATUS 的命令
ADDED, REMOVED, UPDATED = 1, 2, 3                                  # 演出里的 status_change
NO_CRAFT, NO_ART, NO_ITEM, STUN, PETRIFY, CHAOS, BLIND, SLEEP, POISON, BURN, FREEZE, INTERRUPT = 1024, 1025, 1026, 1040, 1041, 1042, 1043, 1045, 1046, 1047, 1048, 1059
FROZEN = (STUN, PETRIFY, SLEEP, FREEZE)                            # 不能行动
HELPLESS = (*FROZEN, CHAOS)                                        # 必中；也不能自己操作
OPEN = (STUN, SLEEP, CHAOS)                                        # 必暴击
BREAKS = (*HELPLESS, NO_ART, INTERRUPT)                            # 打断咏唱（文本 76603）
DOT = {POISON: "poison", BURN: "burn", FREEZE: "freeze"}           # 行动结束时扣血，比例在 rules/battle.json
AILMENTS = (NO_CRAFT, NO_ART, NO_ITEM, STUN, PETRIFY, CHAOS, BLIND, SLEEP, POISON, BURN, FREEZE)
FLAGS = {NO_ART: 1, NO_CRAFT: 2, NO_ITEM: 3, **{case: 5 for case in FROZEN}, CHAOS: 9}        # → RoleStatusFlag，客户端要 1–13 全给
_PAIRS = [*enumerate((2, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 17, 19), 256), *enumerate((16, 18, 20, 21), 336)]
CHANGES = {2 * half + down: (attr, -1 if down else 1) for half, attr in _PAIRS for down in (0, 1)}      # 能力值增减：case → (属性, 正负)
RATES = range(15, 22)                                              # 命中、回避、暴击这几个本身就是率，百分比直接加
CAPS = {4: 100, 19: 75, **{a: 50 for a in (6, 7, 8, 9, 10, 12, 13)}}                          # 客户端 ATTR_CAP_PERCENT：一个来源最多加减百分之几
TOTAL_CAP = 100                                                    # 各来源合计
HARMFUL = {*AILMENTS, INTERRUPT, *E.LOSSES, E.DEATH, E.FIXED, *(case for case, (_, sign) in CHANGES.items() if sign < 0)}
RESIST_GROUPS = {200000: tuple(case for case, (_, sign) in CHANGES.items() if sign < 0), 199999: (E.GAIN_DELAY,), 200001: (E.DEATH,)}
# ↑ 抗性表里代表一类的编号：能力低下、遅延、即死；其余编号就是那个状态
WORDS = {NO_CRAFT: "封技", NO_ART: "封魔", STUN: "気絶", PETRIFY: "石化", CHAOS: "混乱", BLIND: "暗闇", SLEEP: "睡眠", POISON: "毒", BURN: "炎傷", FREEZE: "凍結", INTERRUPT: "駆動解除", E.DEATH: "戦闘不能"}
EFFECT_WORDS = {E.GAIN_DELAY: "遅延", E.LOSE_CP: "CP", E.LOSE_EP: "EP"}
ATTR_WORDS = {2: "HP", 4: "EP", 6: "STR", 7: "DEF", 8: "ATS", 9: "ADF", 10: "SPD", 11: "MOV", 12: "DEX", 13: "AGL", 14: "RNG", 15: "命中", 16: "命中", 17: "回避", 18: "回避",
              19: "クリティカル", 20: "クリティカル", 21: "クリティカル"}
CURE_ALL, CURE_DECREASES, CURE = 10111, 10112, range(10101, 10111)  # 解除用的状态：全部异常、全部能力低下、10000 + 那种异常的编号。技能说明对出来的
NUMBER = r"(\d+)[%％]の?確率|確率は?(\d+)[%％]"
NO_TEXT = (0, 20000)                                               # 文本编号没填、填了空文本


# ---- 技能附加的状态 ----
def adds(design, skill):
    """技能附加的状态 [{"id", "case", "params", "chance", "bonus", "without", "cures"}]，没做的不列。chance：数字或 rules 里的键，bonus：等级加成；without：附加时一起解除哪些（group_rows 的行）；cures：不附加，只解除这些 case。"""
    out = []
    for n in range(1, 13):
        row = design.row("status", skill["_add%d" % n]) if skill.get("_add%d" % n) else None
        cures = _cured(design, row["_id"]) if row else ()
        if cures:
            out.append({"id": row["_id"], "case": row["_case"], "params": [], "chance": 100, "bonus": 0, "without": [], "cures": cures})
            continue
        if not row or row["_case"] not in CHANGES and row["_case"] not in (*AILMENTS, INTERRUPT, *E.INSTANT):
            continue
        params = skill["_add%d_param" % n] if skill["_add%d_replace" % n] else row["_caseParams"]
        if row["_case"] in (INTERRUPT, *E.INSTANT) or params[0] >= 0:
            group, (percent, bonus) = row["_excludingGroupId"], _odds(design, skill, row["_case"])
            out.append({"id": row["_id"], "case": row["_case"], "params": list(params), "chance": percent, "bonus": bonus,
                        "without": _members(group_rows(design), group) if group else [], "cures": ()})
    return out


def _cured(design, sid):
    if sid in CURE:
        return (design.row("status", sid - 10000)["_case"],)
    return {CURE_ALL: AILMENTS, CURE_DECREASES: tuple(case for case, (_, sign) in CHANGES.items() if sign < 0)}.get(sid, ())


def chance(notes, case):
    """说明一、二里对敌人附加的概率：写了数字就是数字；只说「確率」的是 rules 里的键；提到了没说概率的 100；没提到的，异常和即死按「確率」、别的 100。"""
    said = [x for x in (_said(text, case) for text in notes[:2]) if x is not None]
    return next((x for x in said if isinstance(x, int) and x < 100), said[0] if said else "status_chance" if case in WORDS else 100)


def _said(text, case):
    drop = case not in WORDS                                       # 能力低下、遅延等隔着「、」就不归前面的「確率で」管，异常和即死归
    word = _word(case)
    if case == E.DEATH:
        text = text.replace("即死", word)
    for clause in re.split(r"[・\n。](?![^「]*」)" + ("|、(?![^「]*」)" if drop else ""), text) if word else ():
        at = clause.find(word)
        if at >= 0:
            found = list(re.finditer(NUMBER + "|(高)?確率", clause))
            before = [m for m in found if m.start() < at]
            hit = before[-1] if before else found[0] if found and not drop else None
            if not hit:
                return 100
            return int(hit[1] or hit[2]) if hit[1] or hit[2] else "status_chance_high" if hit[3] else "status_chance"
    return None


def _word(case):
    return ATTR_WORDS[CHANGES[case][0]] if case in CHANGES else {**WORDS, **EFFECT_WORDS}.get(case)


def by_level(text, case):
    """说明三写的这一级：(概率, 加成)，没写的是 None、0。点了名的只管那一种，「追加効果の発生確率+N%」这样没点名的管全部。"""
    word = _word(case)
    parts = [x for x in re.split(r"[、・\n。]", text) if "確率" in x]
    mine = [x for x in parts if word and word in x] or [x for x in parts if "「" not in x and not any(w in x for w in (*WORDS.values(), *ATTR_WORDS.values()))]
    for part in mine:
        fixed, more = re.search(NUMBER, part), re.search(r"確率[^+＋]*[+＋](\d+)[%％]", part)
        if fixed or more:
            return (int(fixed[1] or fixed[2]), 0) if fixed else (None, int(more[1]))
    return None, 0


@functools.lru_cache(maxsize=4)
def _levels(design):
    """{技能组: [各级的行]}。"""
    out = {}
    for row in design.table("skill").values():
        out.setdefault(row["_skillGroup"], []).append(row)
    return out


def _odds(design, skill, case):
    """(概率, 等级加成)。说明一、二的数字各级不同的，已经是这一级的，不再加。"""
    percent = chance(notes_of(design, skill), case)
    fixed, bonus = by_level(notes_of(design, skill)[2], case)
    if fixed is not None:
        return fixed, 0
    if bonus and isinstance(percent, int) and skill.get("_skillGroup") and any(
            chance(notes_of(design, row), case) != percent for row in _levels(design)[skill["_skillGroup"]]):
        bonus = 0
    return percent, bonus


def notes_of(design, skill):
    """说明一、二、三的文字，没填的是空的。"""
    rows = [design.row("text_jp", skill[k]) if skill.get(k) not in (None, *NO_TEXT) else None for k in ("_note1", "_note2", "_note3")]
    return [row["_text"] if row else "" for row in rows]


@functools.lru_cache(maxsize=4)
def group_rows(design):
    """status_group 按组分好：{组: [行]}。"""
    out = {}
    for row in design.table("status_group").values():
        out.setdefault(row["_group"], []).append(row)
    return out


def _members(groups, gid):
    """一组里的行，子组展开。"""
    out = []
    for row in groups.get(gid, ()):
        out += _members(groups, row["_groupSubset"]) if row["_groupSubset"] else [row]
    return out


def resistance(design, role):
    """抗性 {case: 有効率}（百分比，0 完全抵抗），没列的 100。"""
    out = {}
    for row in group_rows(design).get(role["_statusResistOnView"], ()) if role["_statusResistOnView"] else ():
        status = design.row("status", row["_statusId"])
        cases = RESIST_GROUPS.get(row["_statusId"]) or ([status["_case"]] if status else [])
        out.update({case: row["_groupParams"][0] for case in cases})
    return out


def lands(add, target, rules, roll):
    """对敌人附加中不中。roll：0–100 的随机数。"""
    percent = rules[add["chance"]] if isinstance(add["chance"], str) else add["chance"]
    return roll < min(100, percent + add["bonus"]) * target["resist"].get(add["case"], 100) / 100


# ---- 加上、去掉、过一回合。返回演出用的变化 [(ADDED / REMOVED / UPDATED, 状态)] ----
def attach(unit, add):
    if add["cures"]:
        return remove(unit, lambda s: s["case"] in add["cures"])
    if add["case"] in BREAKS:
        unit["spelling"] = None
    if add["case"] == INTERRUPT:
        return []

    def replaced(s):                                               # 同一个状态、同一种异常重新算；互斥的解除
        return s["id"] == add["id"] or s["case"] == add["case"] in AILMENTS or any(
            any(row[k] for k in ("_statusId", "_statusCase")) and row["_statusId"] in (0, s["id"]) and row["_statusCase"] in (0, s["case"]) for row in add["without"])

    out = remove(unit, replaced)
    status = {"id": add["id"], "case": add["case"], "params": add["params"], "tick": 0}
    unit["status"].append(status)
    refresh(unit)
    return [*out, (ADDED, status)]


def remove(unit, which=lambda s: True):
    gone = [s for s in unit["status"] if which(s)]
    if gone:
        unit["status"] = [s for s in unit["status"] if not which(s)]
        refresh(unit)
    return [(REMOVED, s) for s in gone]


def tick(unit, skip=()):
    """自己的一手结束：有回合数的过一回合，到了就解除。skip：这一手刚加上的，不算。"""
    timed = [s for s in unit["status"] if s["params"][0] > 0 and not any(s is x for x in skip)]
    for s in timed:
        s["tick"] += 1
    return [(UPDATED, s) for s in timed if s["tick"] < s["params"][0]] + remove(unit, lambda s: any(s is x for x in timed) and s["tick"] >= s["params"][0])


def shown(status):
    """客户端的 Status。"""
    return {"id": status["id"], "case_params": status["params"], "tick_counter": status["tick"], "event_counter": 0}


# ---- 效果 ----
def has(unit, *cases):
    return any(s["case"] in cases for s in unit["status"])


def banned(unit, art):
    """封魔：不能用アーツ；封技：普攻、クラフト、S クラフト都不行（文本 75543、75548）。"""
    return has(unit, NO_ART if art else NO_CRAFT)


def refresh(unit):
    """重算能力值：百分比按 bare 算，一个来源不超过 CAPS、合计不超过 ±100%，再加固定值。血量、EP 超过新上限的截掉。"""
    percent, points = {}, {}
    for s in unit["status"]:
        if s["case"] in CHANGES:
            attr, sign = CHANGES[s["case"]]
            kind, value = s["params"][1:3]
            book = percent if kind == PERCENT else points
            book[attr] = book.get(attr, 0) + sign * (min(value, CAPS.get(attr, value)) if kind == PERCENT else value)
    unit["attrs"] = dict(unit["raw"])
    for attr in {*percent, *points}:
        rate = max(-TOTAL_CAP, min(TOTAL_CAP, percent.get(attr, 0))) if attr not in RATES else percent.get(attr, 0)
        gain = rate if attr in RATES else D.value(unit["bare"], attr) * rate / 100
        unit["attrs"][attr] = max(MINIMUM.get(attr, 0), math.floor(D.value(unit["raw"], attr) + gain + points.get(attr, 0)))
    S.change(unit)


def flags(unit):
    """客户端的 RoleStatusFlag 计数（213、续战）。13 个键缺一个客户端就报错。"""
    out = {str(i): 0 for i in range(1, 14)}
    for s in unit["status"]:
        if s["case"] in FLAGS:
            out[str(FLAGS[s["case"]])] += 1
    return out


def hit_rate(me, foe, skill, rules):
    """命中率，算上双方的状态。"""
    if has(foe, *HELPLESS):
        return 100
    blind = max((_blindness(s["params"]) or rules["blind"] for s in me["status"] if s["case"] == BLIND), default=0)
    return max(0, D.hit_rate(me, foe, skill, rules) - blind)


def _blindness(params):
    """参数有两种写法：[回合, 降多少] 和 [回合, ValueType, 降多少]。"""
    return params[2] if params[1] in (POINT, PERCENT) else params[1]


def critical_rate(me, foe, rules):
    return 100 if has(foe, *OPEN) else D.critical_rate(me, rules)


def losses(unit, rules):
    """行动结束时毒、炎傷、凍結各扣多少血，最少剩 1。"""
    out, left = [], unit["hp"] - 1
    for s in unit["status"]:
        if s["case"] in DOT:
            loss = min(left, max(1, math.floor(unit["attrs"][S.MAX_HP] * rules[DOT[s["case"]]] / 100)))
            if loss > 0:
                out.append(loss)
                left -= loss
    return out
