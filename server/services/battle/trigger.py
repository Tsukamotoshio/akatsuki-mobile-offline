"""触发效果：什么时候、什么招式、什么条件下，给谁什么。主石英（master.py）和被动的说明（note.py）读出来，由 turn.py 触发。纯函数。

触发 = {"when", "kinds"（哪些招式：skill._type 或 S_CRAFT，空的不限）, "names"（点了名的招式，空的不限）, "magic"（只管魔法 / 物理系，None 不限）, "power"（要是打人的招式）, "guarded"（被护盾挡住也算）,
  "above" / "below"（自己 HP 在百分之几之间）, "until"（只管自己的头几回合，0 不限）, "times"（还能发动几次，-1 不限）, "chance", "each"（每个目标各掷一次的概率）, "gives": [[给谁, 附加项]]}。附加项和 status.adds 的一样，多了 "stack"：叠到几份，0 不叠；"keep"：身上还有就不再给（「上書きされません」）。
"""
from . import state as S

HIT, USE, EVADE, KILL, HURT, GUARD, COUNTER, SAVED, FALL, END, PINCH = "hit", "use", "evade", "kill", "hurt", "guard", "counter", "saved", "fall", "end", "pinch"
# ↑ 打中、出手之后、躲开、打倒、挨打、护盾挡住、反击、撑住没倒下、倒下、自己的一手结束、一手结束时血少
ME, TEAM, MATES, FOE, FOES = "self", "team", "mates", "foe", "foes"      # MATES：自己以外的队友；FOE：打中的人，挨打时是打过来的人；FOES：敌方全体
S_CRAFT = "s"


def make(when, gives, **limits):
    return {"when": when, "kinds": [], "names": [], "magic": None, "power": False, "guarded": False, "above": 0, "below": 100, "until": 0, "times": -1, "chance": 100, "each": 100, **limits, "gives": [list(x) for x in gives]}


def ready(me, trigger, when, skill=None, guarded=False):
    """现在发动不发动，概率另算。skill：这一手的招式。"""
    t, share = trigger, me["hp"] * 100
    if t["when"] != when or (me["hp"] <= 0) != (when == FALL) or not t["times"] or guarded and not t["guarded"] or not t["above"] * me["attrs"][S.MAX_HP] <= share <= t["below"] * me["attrs"][S.MAX_HP]:
        return False
    return (not t["until"] or me["acted"] < t["until"]) and (skill is None or _fits(t, skill))


def _fits(t, skill):
    if t["kinds"] and skill["_type"] not in t["kinds"] and not (S_CRAFT in t["kinds"] and skill["_subType"] == 1):
        return False
    if t["magic"] is not None and t["magic"] != (skill["_atkType"] != 0):
        return False
    return (not t["power"] or bool(skill["_power"])) and (not t["names"] or any(skill["name"].startswith(name) for name in t["names"]))


def targets(battle, me, to, foes=()):
    """活着的。"""
    if to == FOE:
        return [u for u in foes if u["hp"] > 0]
    if to == ME:
        return [me] if me["hp"] > 0 else []
    return [u for u in S.alive(battle) if (u["side"] != me["side"]) == (to == FOES) and (to != MATES or u["order"] != me["order"])]
