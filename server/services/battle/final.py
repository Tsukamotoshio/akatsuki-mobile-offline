"""倒计时归零就进最终阶段的敌人（レイドバトル的 BOSS）。纯函数，turn.act 每次轮到时问 plan。

spec["final"] = {"clock": 时钟图标的状态, "turns": BOSS 自己的几回合, "say": 归零后宣言的那一招, "lift": 宣言时解除的状态, "speed": 宣言后 SPD 加百分之几, "skill": 大技, "guard": 它倒下时队友解除的状态}。
归零前不用大技；归零后轮到时先宣言，之后只用大技，用不了就用普攻。
"""
from . import effect as E
from . import note as N
from . import skill as K
from . import state as S
from . import status as ST
from . import trigger as Q
from .hero import PERCENT

FASTER = 524


def arm(design, battle, final):
    """挂在第一个敌人身上，在 passive.opening 之前调。"""
    boss = S.alive(battle, S.ENEMY)[0]
    boss["final"] = {key: final[key] for key in ("clock", "say", "skill")}
    clock = {**N.plain(ST.BASIC, (final["turns"],)), "id": final["clock"], "holds": []}      # 有 holds 的才会一直挂着
    boss["opening"].append({"_type": K.PASSIVE, "chance": 100, "cast": K.SELF, "adds": [clock]})
    faster = {**N.plain(FASTER, (0, PERCENT, final["speed"])), "id": N.icon(design, FASTER, "final")}
    gives = [(Q.ME, {**N.plain(E.DISPEL, ()), "of": sid}) for sid in final["lift"]] + [(Q.ME, faster)]
    fall = [(Q.TEAM, {**N.plain(E.DISPEL, ()), "of": sid}) for sid in final["guard"]]
    boss["triggers"] += [{**Q.make(Q.USE, gives, names=[K.load(design, final["say"])["name"]], times=1), "key": "final", "src": None}, {**Q.make(Q.FALL, fall), "key": "guard", "src": None}]


def plan(me):
    """→ (现在要宣言的技能，不宣言是 None；这一手能用哪些招式：筛子)。"""
    final = me.get("final")
    if not final:
        return None, lambda sid: True
    if any(s["id"] == final["clock"] for s in me["status"]):
        return None, lambda sid: sid != final["skill"]
    if final["say"]:
        say, final["say"] = final["say"], 0
        return say, None
    return None, lambda sid: sid == final["skill"]
