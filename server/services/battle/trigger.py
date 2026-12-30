"""触发效果：什么时候、什么招式、什么条件下，给谁什么。主石英（master.py）和被动的说明（note.py）读出来，由 turn.py 触发。纯函数。

触发 = {"when", "kinds"（哪些招式：kind 或 S_CRAFT，空的不限）, "names"（点了名的招式，空的不限）, "magic"（只管魔法 / 物理系，None 不限）, "power"（要是打人的招式）, "guarded"（被护盾挡住也算）,
  "need"（自己的 HP / EP / CP 要多少：[[哪个, 是不是百分比, 以上 / 以下 / 未満, 数]]）, "settled"（这一手开始时要满足的，写法同 "need"）, "element"（招式的属性，0 不限）, "during"（身上要有这个编号的状态，0 不限）, "until"（只管自己的头几回合，0 不限）, "times"（还能发动几次，-1 不限）, "chance", "each"（每个目标各掷一次的概率）, "gives": [[给谁, 附加项]]}。附加项和 status.adds 的一样，多了 "stack"：叠到几份，0 不叠；"keep"：身上还有就不再给（「上書きされません」）。
WHILE 只在条件从不满足变成满足的时候给一次（"on"：现在满足着），"mine"：只有给出这个状态的本人用得上；"lapse"：不满足了就收回。STRIKE 的不是给东西，是这一次出手的特性（modifier.PERKS）。
"""
from . import modifier as M
from . import state as S

HIT, USE, EVADE, KILL, HURT, GUARD, COUNTER, SAVED, FALL, END, WHILE, STRIKE, START, COMBO, MISS, SPARED, GONE, FOILED = "hit", "use", "evade", "kill", "hurt", "guard", "counter", "saved", "fall", "end", "while", "strike", "start", "combo", "miss", "spared", "gone", "foiled"
# ↑ 打中、出手之后、躲开、打倒、挨打、护盾挡住、反击、撑住没倒下、倒下、自己的一手结束、条件满足、出手的时候、开战时、打连击的时候（只减少下数）、打空、打中的人撑住没倒下、带着它的状态没了、打中却被护盾挡住
ME, TEAM, MATES, FOE, FOES, OTHERS, NEAR, GIVER = "self", "team", "mates", "foe", "foes", "others", "near", "giver"      # MATES：自己以外的队友；OTHERS：这次没打中的敌人；FOE：打中、打空的人，挨打时是打过来的人，倒下时是打倒自己的人；FOES：敌方全体；NEAR：自己和 NEAR_BY 格内的队友；GIVER：给自己挂上这个状态的人
NEAR_BY = 5                                                        # 「大円」的半径（skill_target 里大円的招式多半是 5）
S_CRAFT, ITEM = "s", "item"


def make(when, gives, **limits):
    return {"when": when, "kinds": [], "names": [], "magic": None, "power": False, "guarded": False, "late": False, "need": [], "settled": [], "element": 0, "during": 0, "until": 0, "times": -1, "chance": 100, "each": 100, "on": False, "mine": False, "lapse": False, **limits, "gives": [list(x) for x in gives]}


def of(me):
    """自己的和身上的状态带着的（status 的 "holds"）。"""
    return [*me["triggers"], *held(me)]


def held(me):
    return [t for s in me["status"] for t in s.get("holds", ())]


def source(me, trigger):
    """带着它的状态是谁给的（Order），自己本来就有的是自己。"""
    return next((s["src"] for s in me["status"] if any(x is trigger for x in s.get("holds", ()))), me["order"])


def ready(me, trigger, when, skill=None, guarded=False):
    """现在发动不发动，概率另算。skill：这一手的招式。"""
    t = trigger
    if t["when"] != when or (me["hp"] <= 0) != (when == FALL) or not t["times"] or guarded and not t["guarded"] or not meets(me, t["need"]) or t["during"] and all(s["id"] != t["during"] for s in me["status"]):
        return False
    return (not t["until"] or me["acted"] < t["until"]) and (skill is None or _fits(t, skill))


def meets(me, need):
    for key, percent, op, limit in need:
        if key == "shield":
            if not any(M.of(me, x) for x in M.SHIELDS):
                return False
            continue
        now, limit = (me[key] * 100, limit * me["attrs"][{"hp": S.MAX_HP, "ep": S.MAX_EP}[key]]) if percent else (me[key], limit)
        if not (now >= limit if op == "以上" else now <= limit if op == "以下" else now < limit):
            return False
    return True


def kind(skill):
    """skill._type；道具的技能在表里也写成クラフト，单算一种。"""
    return skill.get("kind", skill["_type"])


def _fits(t, skill):
    if t["kinds"] and kind(skill) not in t["kinds"] and not (S_CRAFT in t["kinds"] and skill["_subType"] == 1):
        return False
    if t["magic"] is not None and t["magic"] != (skill["_atkType"] != 0):
        return False
    if t["element"] and t["element"] != skill["_element"]:
        return False
    return (not t["power"] or bool(skill["_power"]) or kind(skill) == ITEM and ITEM in t["kinds"]) and (not t["names"] or any(name.startswith(tuple(t["names"])) for name in (skill["name"], skill["name"].removeprefix("真・"))))      # 「洸迅剣」学会的叫「真・洸迅剣」


def targets(battle, me, to, foes=()):
    """活着的。"""
    if to == FOE:
        return [u for u in foes if u["hp"] > 0]
    if to == ME:
        return [me] if me["hp"] > 0 else []
    if to == NEAR:
        return [u for u in S.alive(battle, me["side"]) if S.distance(u, me) <= NEAR_BY]
    assert to != GIVER, "要按状态找是谁给的（source）"
    spared = {me["order"]} if to == MATES else {u["order"] for u in foes} if to == OTHERS else ()
    return [u for u in S.alive(battle) if (u["side"] != me["side"]) == (to in (FOES, OTHERS)) and u["order"] not in spared]
