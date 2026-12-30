"""状态：技能附加了什么、中不中、能力值怎么变、不能做什么、回合怎么数。纯函数。

单位身上的状态 = {"id"（status 表）, "case"（StatusCase）, "params"（6 个数，头一个是回合数，0 不限）, "tick"（过了几回合）, "used" / "cap"（用了几次、能用几次，0 不限）, "bound"（跟着哪个状态一起没，0 没有）, "blocks"（挡住哪些 [[状态, StatusCase, 有効率]]，0 是不限）, "src"（谁加的 Order）, "aura"（指挥给的）, "holds"（它带着的触发效果）, "domain"（护盾是哪种領域）, "bars"（再也得不到哪几种领域的护盾）}，放在 unit["status"]。
能力值：unit["raw"] 是没有状态时的，unit["bare"] 是没算装备的（百分比按它算），unit["attrs"] 是算进状态后的，状态一变就重算。
做了能力值增减、AILMENTS 里的异常和它们的解除、modifier.py 里的；当场结算的效果（effect.INSTANT）也从 adds 列出，由 turn.py 结算；别的 StatusCase 不附加。
"""
import copy
import functools
import logging
import math
import re

from . import damage as D
from . import effect as E
from . import modifier as M
from . import state as S
from . import trigger as Q
from . import wording as W
from .hero import MINIMUM, PERCENT, POINT

SYNC, APPEND, REMOVE, TICK, USE = 512, 513, 514, 515, 516          # C_STATUS 的命令；SYNC 换掉整个池
ADDED, REMOVED, UPDATED, USED = 1, 2, 3, 4                         # 前三个是演出里的 status_change；USED 是用掉一次，演出里也算更新
PASSIVE, AURA = 3, 4                                               # skill._type；AURA 是指挥（Command）
REGEN = 10302                                                      # アースグロウ
REGENS = {10301: ("cp", POINT, 10), REGEN: ("hp", PERCENT, 10), 10303: ("hp", PERCENT, 10), 10304: ("ep", PERCENT, -5)}
# ↑ 每次行动后加减的 [回合, ValueType, 值]，status 表里是没有效果的一行，技能表只给回合数。量照旧实现，10304 照道具的说明
BASIC = 1                                                          # 自己没有效果的状态，有的带着一组：附加时解除组里的，留在身上时还挡住它们
NO_CRAFT, NO_ART, NO_ITEM, STUN, PETRIFY, CHAOS, BLIND, SLEEP, POISON, BURN, FREEZE, INTERRUPT = 1024, 1025, 1026, 1040, 1041, 1042, 1043, 1045, 1046, 1047, 1048, 1059
FROZEN = (STUN, PETRIFY, SLEEP, FREEZE)                            # 不能行动
HELPLESS = (*FROZEN, CHAOS)                                        # 必中；也不能自己操作
OPEN = (STUN, SLEEP, CHAOS)                                        # 必暴击
BREAKS = (*HELPLESS, NO_ART, INTERRUPT)                            # 打断咏唱（文本 76603）
DOT = {POISON: "poison", BURN: "burn", FREEZE: "freeze"}           # 行动结束时扣血，比例在 rules/battle.json
AILMENTS = (NO_CRAFT, NO_ART, NO_ITEM, STUN, PETRIFY, CHAOS, BLIND, SLEEP, POISON, BURN, FREEZE, M.TAUNT)
FLAGS = {NO_ART: 1, NO_CRAFT: 2, NO_ITEM: 3, **{case: 5 for case in FROZEN}, CHAOS: 9, M.UNDYING: 6, M.INVISIBLE: 11, M.TAUNT: 12}        # → RoleStatusFlag，客户端要 1–13 全给
_PAIRS = [*enumerate((2, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 17, 19), 256), *enumerate((16, 18, 20, 21), 336)]
CHANGES = {2 * half + down: (attr, -1 if down else 1) for half, attr in _PAIRS for down in (0, 1)}      # 能力值增减：case → (属性, 正负)
SHIFTS = {**{first + 2 * e + down: ((base + 1 + e,), -1 if down else 1) for first, base in ((542, D.ELEMENT), (680, D.EP_COST)) for e in range(7) for down in (0, 1)},
          **{first + down: (tuple(range(base + 1, base + 8)), -1 if down else 1) for first, base in ((556, D.ELEMENT), (1060, D.EP_COST)) for down in (0, 1)},
          **{first + down: ((attr,), -1 if down else 1) for first, attr in ((694, D.CP_COST), (696, D.CP_COST_POINT), (698, 22), (700, 23), (702, D.DAMAGE_RATE), (704, D.DAMAGE_POINT), (706, D.REDUCE_RATE), (708, D.REDUCE_POINT))
             for down in (0, 1)}}                                  # 率和消耗的增减：case → (哪些属性, 正负)。百分比和点数一样直接加，没有上限
WORSE_UP = (*range(542, 558), *range(680, 698), 1060, 1061)        # 这些是越高越坏
RATES = range(15, 22)                                              # 命中、回避、暴击这几个本身就是率，百分比直接加
CAPS = {4: 100, 19: 75, **{a: 50 for a in (6, 7, 8, 9, 10, 12, 13)}}                          # 客户端 ATTR_CAP_PERCENT：一个来源最多加减百分之几
TOTAL_CAP = 100                                                    # 各来源合计
ATTACHED = {*AILMENTS, *CHANGES, *SHIFTS, *M.CASES}                 # 会留在身上的
HARMFUL = {*AILMENTS, INTERRUPT, *E.LOSSES, E.DEATH, E.FIXED, *M.HARMFUL, *(case for case, (_, sign) in CHANGES.items() if sign < 0),
           *(case for case, (_, sign) in SHIFTS.items() if (sign > 0) == (case in WORSE_UP))}
LATER = {1044: "敌人逃走，没有人带", 1076: "主石英按说明做", 1077: "主石英按说明做", 1282: "结算时给（services/battle_reward）", 4102: "地城士气"}      # 技能表里有、不当状态附加的
RESIST_GROUPS = {200000: tuple(case for case, (_, sign) in CHANGES.items() if sign < 0), 199999: (E.GAIN_DELAY,), 200001: (E.DEATH,)}
# ↑ 抗性表里代表一类的编号：能力低下、遅延、即死；其余编号就是那个状态
WORDS = {NO_CRAFT: "封技", NO_ART: "封魔", STUN: "気絶", PETRIFY: "石化", CHAOS: "混乱", BLIND: "暗闇", SLEEP: "睡眠", POISON: "毒", BURN: "炎傷", FREEZE: "凍結", INTERRUPT: "駆動解除", E.DEATH: "戦闘不能", M.TAUNT: "挑発"}
SHIELD_WORDS = "領域|防御|反射|シールド|障壁"
EFFECT_WORDS = {E.GAIN_DELAY: "遅延", E.LOSE_CP: "CP", E.LOSE_EP: "EP", 712: "崩し", 707: "被ダメージ", 696: "CP消費", **dict.fromkeys(M.SHIELDS, SHIELD_WORDS)}
OPENING_WORDS = {**dict.fromkeys(M.SHIELDS, SHIELD_WORDS), BASIC: "異常|低下", M.UNDYING: "戦闘不能"}      # 开战按概率给的那几种
ATTR_WORDS = {2: "HP", 4: "EP", 6: "STR", 7: "DEF", 8: "ATS", 9: "ADF", 10: "SPD", 11: "MOV", 12: "DEX", 13: "AGL", 14: "RNG", 15: "命中", 16: "命中", 17: "回避", 18: "回避",
              19: "クリティカル", 20: "クリティカル", 21: "クリティカル"}
DECREASES = tuple(case for case, (_, sign) in CHANGES.items() if sign < 0)
CURE = range(10101, 10111)                                         # 解除用的状态：10000 + 那种异常的编号
CURES = {10111: AILMENTS, 10112: DECREASES, 10113: (NO_CRAFT, NO_ART, CHAOS), 10114: (SLEEP, CHAOS, STUN), 10115: (STUN, SLEEP, PETRIFY), 10117: (NO_CRAFT, NO_ART), 10118: (*AILMENTS, *DECREASES)}
# ↑ 解除好几种的。技能和道具的说明对出来的
SPECIAL = {*REGENS, *CURE, *CURES}                                  # 编号本身有意思，不能借来当图标
NUMBER = r"(\d+)[%％]の?確率|確率は?(\d+)[%％]"
FIRM = re.compile(r"※[^\n]*戦闘不能回避(?:効果)?(?:（[^）]*）)?は(?:解除|無効)[/・と](?:無効|解除)[がは]?でき(?:ない|ません)")      # 解除不了的「戦闘不能回避」
UNSAFE = re.compile("※(物理|魔法)攻撃によりこの効果は貫通が可能")      # 「戦闘不能回避」挡不住的那种攻击
TOGETHER = re.compile(r"領域」が切れると、[^。\n]*戦闘不能回避[^。\n]*を解除")
NO_TEXT = (0, 20000)                                               # 文本编号没填、填了空文本
log = logging.getLogger(__name__)


# ---- 技能附加的状态 ----
def adds(design, skill):
    """技能附加的状态 [{"id", "case", "params", "chance", "bonus", "without", "cures", "cap", "bound", "blocks", "harmful"}]，没做的不列。chance：数字或 rules 里的键，bonus：等级加成；without：附加时一起解除哪些（group_rows 的行）；
    cures：不附加，只解除这些 case；cap：能用几次；bound：跟着哪个护盾状态一起没（「領域」那样，几条不限回合的和有次数的护盾一起给）；blocks：留在身上的时候挡住哪些；harmful：坏的给对方，好的给自己人；domain：护盾是哪种領域（wording.domain）；beaten：说明写了才有，这个「戦闘不能回避」挡不住魔法（True）还是物理（False）攻击。"""
    out, lasting = [], skill["_type"] in (PASSIVE, AURA)
    for n in range(1, 13):
        row = design.row("status", skill["_add%d" % n]) if skill.get("_add%d" % n) else None
        cures = _cured(design, row["_id"]) if row else ()
        if cures:
            out.append({"id": row["_id"], "case": row["_case"], "params": [], "chance": 100, "bonus": 0, "without": [], "cures": cures, "cap": 0, "bound": 0, "blocks": [], "harmful": False})
            continue
        if not row:
            continue
        if row["_id"] in REGENS:
            out.append({"id": row["_id"], "case": row["_case"], "params": [skill["_add%d_param" % n][0], *REGENS[row["_id"]][1:], 0, 0, 0], "chance": 100, "bonus": 0, "without": [], "cures": (), "cap": 0, "bound": 0, "blocks": [], "harmful": False})
            continue
        case, without = row["_case"], _members(group_rows(design), row["_excludingGroupId"]) if row["_excludingGroupId"] else []
        dispel = case == BASIC and without and not row["_event"]
        if not dispel and case not in ATTACHED and case not in (INTERRUPT, *E.INSTANT):
            if case != BASIC:
                log.info("技能 %d 的状态 %d 没有附加：%s", skill["_id"], row["_id"], LATER.get(case, "case %d 不认识" % case))
            continue
        params = skill["_add%d_param" % n] if skill["_add%d_replace" % n] else row["_caseParams"]
        if dispel or case in (INTERRUPT, M.PIERCE, *E.INSTANT) or params[0] >= 0:
            bad = _strips(design, without) if dispel else harmful(case, params)
            percent, bonus = (at_opening(notes_of(design, skill)[0], case), 0) if lasting and not bad else _odds(design, skill, case)
            stays = dispel and params[0] >= (0 if lasting else 1)  # 主动技能的 0 是当场解除，被动的 0 是一直有
            out.append({"id": row["_id"], "case": case, "params": list(params), "chance": percent, "bonus": bonus, "without": without, "cures": (),
                        "cap": row["_eventCounterCap"] if case in M.COUNTED else 0, "bound": 0, "harmful": bad,
                        "blocks": [[r["_statusId"], r["_statusCase"], r["_groupParams"][0]] for r in without if r["_statusId"] or r["_statusCase"]] if stays else []})
    shield = next((a for a in out if a["case"] in M.SHIELDS and a["cap"]), None)
    if shield and not lasting:
        for a in out:
            if a is not shield and a["case"] in ATTACHED and a["case"] not in M.COUNTED and not a["params"][0]:
                a["bound"] = shield["id"]
        out.sort(key=lambda a: a is not shield)                    # 护盾先附加，没中的话跟着它的也不给
    places = [W.domain(m[0]) for m in W.NAMED.finditer(notes_of(design, skill)[0])]
    for a in out:
        if a["case"] in M.SHIELDS:
            a["domain"] = places[0] if places else ""
        if a["case"] == M.UNDYING:
            text = notes_of(design, skill)[0]
            if beaten := UNSAFE.search(text):
                a["beaten"] = beaten[1] == "魔法"
            if FIRM.search(text):
                a["firm"] = True
            if shield and TOGETHER.search(text):
                a["bound"] = shield["id"]
    return out


def harmful(case, params):
    """是不是坏的状态；增减写成负数的反过来。"""
    at = 2 if case in SHIFTS else M.VALUE_AT.get(case)
    return (case in HARMFUL) != (at is not None and params[at] < 0)


def _strips(design, members):
    """解除一组状态：组里好的不比坏的少，就是用来对付敌人的。"""
    cases = [row["_statusCase"] or (design.row("status", row["_statusId"]) or {"_case": BASIC})["_case"] for row in members]
    return 2 * sum(case in HARMFUL or case == E.GAIN_DELAY for case in cases) <= sum(case in ATTACHED for case in cases)


def _cured(design, sid):
    if sid in CURE:
        return (design.row("status", sid - 10000)["_case"],)
    return CURES.get(sid, ())


def chance(notes, case, unsaid="status_chance"):
    """说明一、二里对敌人附加的概率：写了数字就是数字；只说「確率」的是 rules 里的键；提到了没说概率的 100；没提到的，异常和即死按 unsaid、别的 100。"""
    said = [x for x in (_said(text, case) for text in notes[:2]) if x is not None]
    return next((x for x in said if isinstance(x, int) and x < 100), said[0] if said else unsaid if case in WORDS else 100)


def at_opening(text, case):
    """被动给自己人的：说明里「戦闘開始…N%の確率で」给的护盾、免疫等按 N，别的一定有。"""
    word = OPENING_WORDS.get(case)
    for item in re.split(r"\n(?=\s*[0-9A-Z]+[.．])", text) if word else ():
        odds = re.search(r"戦闘開始[^\n]{0,30}?(\d+)[%％]の確率", item)
        if odds and re.search(word, item):
            return int(odds[1])
    return 100


def _said(text, case):
    drop = case not in WORDS                                       # 能力低下、遅延等隔着「、」就不归前面的「確率で」管，异常和即死归
    word = _word(case) or ""
    if case == E.DEATH:
        text = text.replace("即死", word)
    for clause in re.split(r"[・\n。](?![^「]*」)" + ("|、(?![^「]*」)" if drop else ""), text) if word else ():
        at = re.search(word, clause)
        if at:
            found = list(re.finditer(NUMBER + "|(高)?確率", clause))
            before = [m for m in found if m.start() < at.start()]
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
    mine = [x for x in parts if word and re.search(word, x)] or [x for x in parts if "「" not in x and not any(w in x for w in (*WORDS.values(), *ATTR_WORDS.values()))]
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
    percent = chance(notes_of(design, skill), case, **({"unsaid": 100} if skill["_type"] in (PASSIVE, AURA) else {}))      # 被动用「次の効果」带过的没有概率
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
    return roll < min(100, percent + add["bonus"]) * target["resist"].get(add["case"], 100) / 100 * passes(target, add) / 100


def passes(unit, add):
    """身上的免疫放过百分之几。"""
    if add["case"] in M.SHIELDS and any(M.among(add, s["bars"]) for s in unit["status"] if "bars" in s):
        return 0
    return min((rate for s in unit["status"] for sid, case, rate in s["blocks"] if sid in (0, add["id"]) and case in (0, add["case"])), default=100)


# ---- 加上、去掉、过一回合。返回演出用的变化 [(ADDED / REMOVED / UPDATED, 状态)] ----
def strength(params):
    return sum(map(abs, params[1:]))


def outranked(unit, add):
    """同一个状态，身上的已经比它强：先看是不是不限回合，再看数值。一样强又过了回合、用过次数的，重新算。"""
    def rank(params):
        return params[0] == 0, strength(params)

    return any(s["id"] == add["id"] and (rank(s["params"]) > rank(add["params"]) or rank(s["params"]) == rank(add["params"]) and not s["tick"] and not s["used"]) for s in unit["status"])


def stacked(unit, add):
    """能叠几份的（add["stack"]）：在身上那份的基础上再加一份的附加项。"""
    old = next((s["params"] for s in unit["status"] if s["id"] == add["id"]), None) if add.get("stack") else None
    at = [3, 4] if add["case"] == M.BY_TYPE else [2 if add["case"] in CHANGES or add["case"] in SHIFTS else M.VALUE_AT.get(add["case"], 2)]
    return add if not old else {**add, "params": [min(old[i] + v, v * add["stack"], key=abs) if i in at else v for i, v in enumerate(add["params"])]}


def attach(unit, add, src=None, aura=False):
    """src：谁加的（Order）；aura：是指挥给的。"""
    if add["cures"]:
        safe = [M.UNDYING] if E.STRIP not in add["cures"] and passes(unit, {"id": 0, "case": E.STRIP}) == 0 else []      # 「必ず」：不管这种免疫
        return remove(unit, lambda s: s["case"] in add["cures"] and s["case"] not in safe and not s.get("firm") and (s["case"] not in M.SHIELDS or M.among(s, add.get("domains"))))
    if add["bound"] and not any(s["id"] == add["bound"] for s in unit["status"]):
        return []
    if any(s["id"] == add["id"] and not s["params"][0] and not s["cap"] and strength(s["params"]) >= strength(add["params"]) for s in unit["status"]):
        return []                                                  # 已经有不限回合又不弱的，限时的不顶替它
    if add["case"] in BREAKS:
        unit["spelling"] = None
    if add["case"] == INTERRUPT:
        return []

    def replaced(s):                                               # 同一个状态、同一种异常重新算；互斥的解除
        return s["id"] == add["id"] or s["case"] == add["case"] in AILMENTS or any(
            any(row[k] for k in ("_statusId", "_statusCase")) and row["_statusId"] in (0, s["id"]) and row["_statusCase"] in (0, s["case"]) for row in add["without"])

    out = remove(unit, replaced)
    if add["case"] == BASIC and not add["blocks"] and "bars" not in add and "holds" not in add and add["id"] not in REGENS:                 # 只解除，自己不留下
        return out
    status = {"id": add["id"], "case": add["case"], "params": add["params"], "tick": 0, "used": 0, "cap": add["cap"], "bound": add["bound"], "blocks": add["blocks"], "src": src, "aura": aura, **{k: add[k] for k in ("last", "beaten", "firm", "domain", "bars") if k in add}, **({"holds": copy.deepcopy(add["holds"])} if "holds" in add else {})}
    unit["status"].append(status)
    refresh(unit)
    return [*out, (ADDED, status)]


def remove(unit, which=lambda s: True):
    gone = [s for s in unit["status"] if which(s)]
    if gone:
        while more := [s for s in unit["status"] if s["bound"] and any(s["bound"] == g["id"] for g in gone) and not any(s is g for g in gone)]:      # 护盾带着载体，载体带着数值
            gone += more
        unit["status"] = [s for s in unit["status"] if not any(s is g for g in gone)]
        refresh(unit)
    return [(REMOVED, s) for s in gone]


def renew(unit, sid, turns):
    """这个状态和跟着它的，从头再算 turns 回合；剩下的不比这少就不动。"""
    if any(s["id"] == sid and s["params"][0] - s["tick"] >= turns for s in unit["status"]):
        return []
    kept = sorted((s for s in unit["status"] if sid in (s["id"], s["bound"])), key=lambda s: s["id"] != sid)
    out = []
    for s in kept:
        out += attach(unit, {**s, "params": [turns, *s["params"][1:]], "without": [], "cures": []}, s["src"], s["aura"])
        if "holds" in s and out[-1][0] == ADDED:
            out[-1][1]["holds"] = s["holds"]                       # 还是那几个触发，剩几次接着算
    return out


def spread(me, unit, sid, turns):
    """me 身上的这个状态和跟着它的，照样给 unit 一份。"""
    out = []
    for s in sorted((s for s in me["status"] if sid in (s["id"], s["bound"])), key=lambda s: s["id"] != sid):
        out += attach(unit, {**s, "params": [turns, *s["params"][1:]], "without": [], "cures": []}, s["src"])
    return out


def refill(unit, pool, trigger, add, src):
    """「「緋の領域」/1回を再獲得する」：同一种領域的护盾，连同带着 trigger 的状态和跟着它们的，照样从头再来。pool：护盾用掉之前身上的状态。"""
    old = next((s for s in pool if s["case"] in M.SHIELDS and s.get("domain", "") == add["domain"]), add)
    kin = [s for s in pool if any(x is trigger for x in s.get("holds", ()))]
    while more := [s for s in pool if s is not old and not any(s is k for k in kin) and s["bound"] and s["bound"] in (old["id"], *(k["id"] for k in kin))]:
        kin += more
    out = attach(unit, {**add, "id": old["id"], "bound": 0}, src)
    for s in kin:
        out += attach(unit, {**s, "params": [add["params"][0] * bool(s["params"][0]), *s["params"][1:]], "without": [], "cures": []}, s["src"], s["aura"])
        if "holds" in s and out[-1][0] == ADDED:
            out[-1][1]["holds"] = s["holds"]                       # 还是那几个触发，剩几次接着算
    return out


def use(unit, status):
    """用掉一次，次数到了就解除。"""
    status["used"] += 1
    return remove(unit, lambda s: s is status) if status["used"] == status["cap"] else [(USED, status)]


def tick(unit, skip=()):
    """自己的一手结束：有回合数的过一回合，到了就解除。skip：这一手刚加上的，不算。"""
    timed = [s for s in unit["status"] if s["params"][0] > 0 and not any(s is x for x in skip)]
    for s in timed:
        s["tick"] += 1
    return [(UPDATED, s) for s in timed if s["tick"] < s["params"][0]] + remove(unit, lambda s: any(s is x for x in timed) and s["tick"] >= s["params"][0])


def shown(status):
    """客户端的 Status。"""
    return {"id": status["id"], "case_params": status["params"], "tick_counter": status["tick"], "event_counter": status["used"]}


def pools(units):
    """整个状态池，C_STATUS SYNC 的内容。"""
    return {"pools": {u["uid"]: [shown(s) for s in u["status"]] for u in units if u["status"]}}


# ---- 效果 ----
def has(unit, *cases):
    return any(s["case"] in cases for s in unit["status"])


def banned(unit, kind):
    """kind：trigger.kind。封魔：不能用アーツ；封技：普攻、クラフト、S クラフト都不行（文本 75543、75548）。"""
    return has(unit, {Q.ITEM: NO_ITEM, 1: NO_ART}.get(kind, NO_CRAFT))


def refresh(unit):
    """重算能力值：百分比按 bare 算，一个来源不超过 CAPS、合计不超过 ±100%，再加固定值和 SHIFTS。血量、EP 超过新上限的截掉。"""
    percent, points = {}, {}
    for s in unit["status"]:
        if s["case"] in CHANGES:
            attr, sign = CHANGES[s["case"]]
            kind, value = s["params"][1:3]
            book = percent if kind == PERCENT else points
            book[attr] = book.get(attr, 0) + sign * (min(value, CAPS.get(attr, value)) if kind == PERCENT else value)
        elif s["case"] in SHIFTS:
            attrs, sign = SHIFTS[s["case"]]
            points.update({attr: points.get(attr, 0) + sign * s["params"][2] for attr in attrs})
    unit["attrs"] = dict(unit["raw"])
    for attr in {*percent, *points}:
        rate = max(-TOTAL_CAP, min(TOTAL_CAP, percent.get(attr, 0))) if attr not in RATES else percent.get(attr, 0)
        gain = rate if attr in RATES else D.value(unit["bare"], attr) * rate / 100
        unit["attrs"][attr] = max(MINIMUM.get(attr, 0), math.floor(D.value(unit["raw"], attr) + gain + points.get(attr, 0)))
    S.change(unit)


NO_FLAGS = {str(i): 0 for i in range(1, 14)}


def flags(unit):
    """客户端的 RoleStatusFlag 计数（213、续战）。13 个键缺一个客户端就报错。"""
    out = dict(NO_FLAGS)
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
    """隐身时出手必暴击（wiki）。"""
    return 100 if has(foe, *OPEN) or has(me, M.INVISIBLE) else D.critical_rate(me, rules)


def regens(unit):
    """行动结束时持续加减的 [(hp / ep / cp, 量)]。"""
    tops = {"hp": S.MAX_HP, "ep": S.MAX_EP}
    return [(key, int(unit["attrs"][tops[key]] * s["params"][2] / 100) if s["params"][1] == PERCENT else s["params"][2]) for s in unit["status"] for key in [REGENS.get(s["id"], [None])[0]] if key]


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
