"""一场战斗的状态：单位、咏唱、胜负。纯函数，状态是普通字典。

battle：{"units": {Order: 单位}, "line": 行动顺序（timeline.py）}
单位：{"order", "side"（player / enemy）, "uid", "role", "lv", "attrs"（RoleAttribute → 值）, "element", "size"（1 占 3×3）, "atk"（普攻的技能）, "skills"（会的其他技能）, "passives"（带着的常驻加成，见 passive.py）, "counter"（反击的技能）, "opening" / "traits"（主石英的效果，见 master.py）, "triggers"（触发效果，见 trigger.py；开战时加上被动的）, "acted"（过了自己的几手）, "hp", "ep", "cp", "pos": [x, y], "spelling"（咏唱中：{"skill", "point" 或 "target", "ally", "fallen"}，否则 None；
  ally：对自己人用，fallen：能选倒下的单位，如复活魔法），
  "raw" / "bare" / "status" / "resist"：没有状态时的能力值、百分比增减按它算的基础值、身上的状态、抗性，见 status.py；"table"：敌人按角色表算的能力值，关卡规则改过的和 raw 不一样，客户端开场只知道这个；"rates"：客户端现在按哪些延迟率算，见 modifier.rates；"full"：开场的血量，只有计分的战斗有；"final"：倒计时归零进最终阶段的敌人，见 final.py}
Order：我方先发从 0 起，替补只占号不进场，敌人接在替补后面。
"""
import copy

from . import timeline as T

PLAYER, ENEMY = "player", "enemy"
MAX_HP, MAX_EP, SPD = 2, 4, 10                                     # RoleAttribute
MAX_CP = 200
SCORED = 2                                                         # BattleType.Challenge：右上角显示分数
PILLAR = 4092                                                      # 「スードルード」里打不动的那种才带的被动：STR 0、DEF 几万，只给同伴回复和加速
CP_GAIN = 260                                                      # StatusCase：挡住它的状态（CP獲得無効）连打人、挨打得的 CP 也挡


def unit(side, uid, role, lv, attrs, pos, hp=None, ep=None, cp=0, element=0, size=0, atk=0, skills=(), bare=None, resist=None, passives=(), counter=0, master=None):
    return {"side": side, "uid": uid, "role": role, "lv": lv, "attrs": dict(attrs), "raw": dict(attrs), "bare": dict(bare or attrs), "status": [], "resist": resist or {}, "pos": list(pos), "spelling": None, "acted": 0, "rates": {}, "element": element, "size": size, "atk": atk, "skills": list(skills), "passives": list(passives), "counter": counter,
            **copy.deepcopy(master or {"opening": [], "triggers": [], "traits": {}}),
            "hp": attrs[MAX_HP] if hp is None else hp, "ep": attrs[MAX_EP] if ep is None else ep, "cp": cp}


def create(starters, bench, enemies):
    """starters / enemies：单位列表；bench：替补人数。"""
    units = {order: {**u, "order": order} for order, u in [*enumerate(starters), *enumerate(enemies, len(starters) + bench)]}
    return {"units": units, "line": T.start({order: u["attrs"][SPD] for order, u in units.items() if u["hp"] > 0})}


def score(battle):
    """レイドバトル的分数：敌人一共掉了多少血，回复了的不算。"""
    return int(sum(max(0, u["full"] - u["hp"]) for u in battle["units"].values() if "full" in u))


def current(battle):
    return battle["units"][battle["line"][0][0]]


def alive(battle, side=None):
    return [u for u in battle["units"].values() if u["hp"] > 0 and side in (None, u["side"])]


def on_field(battle):
    """场上占着格子的：倒下的敌人离场，倒下的我方还躺在原地。"""
    return [u for u in battle["units"].values() if u["hp"] > 0 or u["side"] == PLAYER]


def foes(battle, unit):
    return [u for u in alive(battle) if u["side"] != unit["side"]]


def distance(a, b):
    return ((a["pos"][0] - b["pos"][0]) ** 2 + (a["pos"][1] - b["pos"][1]) ** 2) ** 0.5


def nearest(unit, units):
    """离得最近的一个，同距离取 Order 小的；没有返回 None。"""
    return min(units, key=lambda u: (distance(unit, u), u["order"]), default=None)


def pillar(unit):
    """不用打倒的石柱：别的敌人都倒下就算赢（攻略 wiki 留言：石柱以外的打倒，战斗就结束）。"""
    return PILLAR in unit["passives"]


def winner(battle):
    """敌人全倒（石柱不算，除非只有石柱）→ player；先发全倒 → enemy（替补不能上场）；都还在 → None。同时全倒算我方赢。"""
    left, others = alive(battle, ENEMY), any(u["side"] == ENEMY and not pillar(u) for u in battle["units"].values())
    return PLAYER if not left or others and all(map(pillar, left)) else None if alive(battle, PLAYER) else ENEMY


def change(unit, hp=0, ep=0, cp=0):
    """加减资源，返回实际变化 {"hp", "ep", "cp"}。倒下的 CP 归零（文本 4066）。"wither"：回复 HP 的效果少百分之几（試練の道）；"floor"：HP 最少剩这么多（教学战）。"""
    before = {k: unit[k] for k in ("hp", "ep", "cp")}
    hp = hp * (100 - unit.get("wither", 0)) // 100 if hp > 0 else hp
    if cp > 0 and any(case == CP_GAIN for s in unit["status"] for _, case, _ in s["blocks"]):
        cp = 0
    limits = {"hp": unit["attrs"][MAX_HP], "ep": unit["attrs"][MAX_EP], "cp": MAX_CP}
    for key, amount in (("hp", hp), ("ep", ep), ("cp", cp)):
        unit[key] = max(min(unit.get("floor", 0), unit[key]) if key == "hp" else 0, min(limits[key], unit[key] + amount))
    if not unit["hp"]:
        unit["cp"] = 0
    return {k: unit[k] - v for k, v in before.items()}


def bury(battle):
    """一手结束：把 HP 归零的单位移出行动顺序、收掉它们的咏唱，队首延迟归零。返回这次倒下的 Order。"""
    down = [order for order, _ in battle["line"] if battle["units"][order]["hp"] <= 0]
    for order in down:
        T.remove(battle["line"], order)
        battle["units"][order]["spelling"] = None
    T.rebase(battle["line"])
    return down


def retarget(battle, down):
    """咏唱目标在这一手倒下（down：bury 的返回值）：对敌人的改成离施法者最近的存活敌人，对自己人的改成施法者自己（原版规则）。返回改了的施法者。
    要在这一手的 226 之前调用，客户端演出倒下时就按新目标挪法术区域。"""
    changed = []
    for caster in alive(battle):
        spelling = caster["spelling"]
        if not spelling or spelling.get("target") not in down or spelling.get("fallen"):
            continue
        target = caster if spelling["ally"] else nearest(caster, foes(battle, caster))
        if target:                                                 # 敌人全倒时战斗已经结束，不用改
            spelling["target"] = target["order"]
            changed.append(caster)
    return changed
