"""替一个单位决定做什么：敌人，和打开了自动战斗的我方。纯函数。

有依据的：半自动只用普攻，自动会用クラフト、S クラフト、アーツ（wiki 戦闘 オート戦闘）。原版怎么选招、选谁没有资料（role._aiPolicy 指的表客户端里没有），下面是自定的：
  1. 自己人有血量低于 ai_heal% 的，会回复就先回复，有人倒下会复活的先复活；
  2. CP 够就放 S クラフト；会打人的 S クラフト、离得不远了（ai_save 起）就攒着，不用花 CP 的；
  3. 我方：打得着的招式和目标里，单位时间打掉的血最多的；敌人：ai_skill% 的机会随机用一招，否则普攻，目标在打得着的里随机，范围招式打人最多的地方；
  4. 什么都打不着，往最近的敌人走。
隐身的不能当目标，被挑発的只盯着挑発它的（wiki）。没有威力、只附加状态的：对方还没中的才用；加给自己人的只有敌人会用，还没有这个状态、或者有异常可解除的才给。
"""
from . import effect as E
from . import ground as G
from . import modifier as M
from . import skill as K
from . import state as S
from . import status as ST
from . import trigger as Q

RNG = 14


def reach(me, skill):
    return skill["_rng"] + (me["attrs"][RNG] if skill["_plusRoleRng"] else 0) + (me["traits"].get(M.ITEM_RANGE, 0) if Q.kind(skill) == Q.ITEM else 0)


def is_cast(skill):
    """要先咏唱、下一次轮到时才发动。"""
    return skill["_type"] == K.ART and skill["_spellDelay"] > 0


def prey(me, units):
    """能盯上的敌人，有别的就不盯石柱。挑発它的倒下了或者看不见了，就和平时一样。"""
    foes = [u for u in units if u["side"] != me["side"] and u["hp"] > 0 and not ST.has(u, M.INVISIBLE)]
    by = {s["src"] for s in M.of(me, M.TAUNT)}
    return [u for u in foes if u["order"] in by] or [u for u in foes if not S.pillar(u)] or foes


def plans(me, units, skill, steps, rules, worth=None):
    """skill 能怎么放：[{"skill", "to" 站哪, "at" 点的格子, "anchor" 选的单位, "targets", "value" 预计打掉（回复）的血}]，打不着的不列。"""
    out, steps, seen = [], {tuple(me["pos"]): 0} if is_cast(skill) else steps, {u["order"] for u in prey(me, units)}
    for anchor in units:
        if anchor["side"] != me["side"] and anchor["order"] not in seen or not K.allowed(me, anchor, skill["cast"] if skill["on_map"] else skill["select"]):
            continue
        cells = {tuple(anchor["pos"])} if skill["on_map"] else G.body(anchor["pos"], anchor["size"])
        to, ok = G.stand(me, cells, reach(me, skill), steps)
        there = {**me, "pos": to}
        at = to if anchor["order"] == me["order"] else anchor["pos"]
        targets = K.hits(there, [there if u["order"] == me["order"] else u for u in units], skill, at) if ok else []
        value = sum((worth or _worth)(me, u, skill, rules) for u in targets)
        if value > 0:
            out.append({"skill": skill, "to": to, "at": at, "anchor": anchor["order"], "targets": [u["order"] for u in targets], "value": value})
    return out


def _worth(me, unit, skill, rules):
    if unit["side"] == me["side"]:
        return E.healing(me, unit, skill, rules)
    if unit["hp"] <= 0:
        return 0
    if not skill["_power"]:
        return int(any(a["harmful"] and a["case"] not in (ST.INTERRUPT, ST.BASIC) and not any(s["id"] == a["id"] for s in unit["status"]) for a in skill["adds"]))
    return min(unit["hp"], M.damage(me, unit, skill, rules)) * ST.hit_rate(me, unit, skill, rules) / 100


def _helps(me, unit, skill, rules):
    """支援的招式对这个自己人有没有用。"""
    return int(unit["side"] == me["side"] and unit["hp"] > 0 and any(
        ST.has(unit, *a["cures"]) if a["cures"] else a["case"] in ST.ATTACHED and not a["harmful"] and not any(s["id"] == a["id"] for s in unit["status"]) for a in skill["adds"]))


def choose(me, units, skills, normal, steps, rules, rng):
    """units：场上的单位；skills：会的招式（只用普攻时给空的）；normal：普攻；steps：走得到的格子。返回 plans 的一项，没有打得着的返回 None。"""
    def options(some):
        return [found for found in (plans(me, units, s, steps, rules) for s in some) if found]

    ready = [s for s in skills if K.usable(me, s)]
    attacks = [s for s in ready if s["cast"] & K.FOE]
    mine = [u for u in units if u["side"] == me["side"]]
    fallen, hurt = {u["order"] for u in mine if u["hp"] <= 0}, any(0 < u["hp"] < u["attrs"][S.MAX_HP] * rules["ai_heal"] / 100 for u in mine)
    heals = [p for found in options(s for s in ready if not s["cast"] & K.FOE) for p in found] if fallen or hurt else []
    heals = [p for p in heals if fallen & set(p["targets"]) and any(a["case"] == E.REVIVE for a in p["skill"]["adds"])] or (heals if hurt else [])
    if heals:
        return max(heals, key=lambda p: p["value"])
    finishers = [p for found in options(s for s in attacks if K.is_scraft(s)) for p in found]
    if finishers:
        return max(finishers, key=lambda p: p["value"])
    saving = me["cp"] >= rules["ai_save"] and any(K.is_scraft(s) and s["cast"] & K.FOE and s["_power"] for s in skills)
    others = options(s for s in attacks if not K.is_scraft(s) and not (saving and s["_expend"] == K.CP and K.cost(me, s)[1]))
    basic = options([normal] if K.usable(me, normal) else [])
    if me["side"] == S.PLAYER:
        return max((p for found in others + basic for p in found), key=lambda p: p["value"] / max(1, M.tarry(me, p["skill"]) + M.cast_tarry(me, p["skill"])), default=None)
    others += [found for s in ready if not s["cast"] & K.FOE and not (saving and s["_expend"] == K.CP and K.cost(me, s)[1]) and (found := plans(me, units, s, steps, rules, _helps))]
    found = rng.choice(others) if others and (not basic or rng.random() * 100 < rules["ai_skill"]) else basic[0] if basic else []
    most = max((len(p["targets"]) for p in found), default=0)
    return rng.choice([p for p in found if len(p["targets"]) == most]) if found else None


def approach(me, units, normal, steps):
    """打不着时走到哪：离最近的敌人最近的一格；没处走、谁都看不见就是原地。"""
    foe = S.nearest(me, prey(me, units))
    return tuple(me["pos"]) if not foe else G.stand(me, G.body(foe["pos"], foe["size"]), reach(me, normal), steps)[0]
