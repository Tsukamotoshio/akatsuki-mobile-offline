"""常驻加成：主石英开场的、被动、指挥（Command）、羁绊、衣替ボーナス、装备附带的技能，敌人的 _addSkills。开战时一次给齐。纯函数。

给谁写在技能的对象里（自己、全队、场上队友、敌方全体），给什么写在 _add1–12。有时机的（Basic 带事件）效果只在说明里，见 note.py，开战时加进各人的 "triggers"；
オーブメント・M 的 LINE 效果也是那一类，它带着的几个被动先不给。
指挥者倒下，指挥给的就没了；复活的人把没有回合、次数限制的拿回来。同一个状态只留强的一份（玩家实测：同名同级的不叠，不同级的叠）。
"""
from ..kizuna import unlocked
from . import effect as E
from . import skill as K
from . import state as S
from . import status as ST
from . import timeline as T
from . import trigger as Q

FIRST = {2: S.PLAYER, 3: S.ENEMY}                                  # mob_group._combatState：我方先制、敵先制
LIMITS = (("hp", S.MAX_HP), ("ep", S.MAX_EP))


# ---- 谁带着什么 ----
def of_hero(design, role, data, crafts, book):
    """data：RoleData.build 的结果；crafts：services/craft.Crafts；book：craft_data。"""
    out = [now or sid for sid, now in K.visible(design, role, data, crafts, book)]
    out += [sid for _, sid in unlocked(design, role["_roleGroup"], data.get("kizuna_members_group_id") or ())]
    out += [row["_skillId"] for row in design.table("avatarbonus").values() if all(str(a) in (data.get("avatar") or {}) for a in row["_avatarIDs"] if a)]
    gear = [design.row("item", worn["iid"]) for worn in (data.get("equipment_item") or {}).values()]
    for eid in (*data["equipment"], *(row["_param1"] for row in gear if row)):
        row = design.row("equipment", eid) if eid else None
        out += [row[k] for k in ("_add1", "_add2", "_add3")] if row else []
    return _lasting(design, out)


def of_mob(design, role):
    return _lasting(design, role["_addSkills"])


def _lasting(design, ids):
    rows = {sid: design.row("skill", sid) for sid in ids if sid}
    return [sid for sid, row in rows.items() if row and row["_type"] in (K.PASSIVE, K.AURA)]


# ---- 给 ----
def _grants(battle, skill):
    """[(带着的人, 给谁, 附加项, 是不是指挥)]。免疫先给，敌方的减益最后。"""
    out = []
    for me in S.alive(battle):
        for row in (*map(skill, me["passives"]), *me["opening"]):
            out += [(me, u, add, row["_type"] == K.AURA) for u in S.alive(battle) if K.allowed(me, u, row["cast"]) for add in row["adds"] if not add["cures"]]
    return sorted(out, key=lambda g: (g[0]["side"] != g[1]["side"], not g[2]["blocks"]))


def _stays(add):
    return add["case"] in ST.ATTACHED or bool(add["blocks"]) or "holds" in add


def _attach(me, unit, add, aura):
    return [] if ST.outranked(unit, add) else ST.attach(unit, add, me["order"], aura)


def _takes(me, unit, add, rules, rng):
    """自己人的代价只有免疫挡得住（「队里有某人时」的加成：自己带一增一减抵消，那个人带的免疫去掉减的）；给敌人的只有坏的。"""
    if me["side"] == unit["side"]:
        return rng.random() * 100 < ST.passes(unit, add) if add["harmful"] else ST.lands(add, unit, rules, rng.random() * 100)
    return add["harmful"] and ST.lands(add, unit, rules, rng.random() * 100)


def _distribute(battle, skill, triggers):
    """有时机的效果交给技能管着的每个自己人。几个人带着同一个的，每人只留一份。src：指挥者们，都倒下就失效；不是指挥给的是 None。"""
    for me in S.alive(battle):
        for sid in me["passives"]:
            aura = skill(sid)["_type"] == K.AURA
            ours = [u for u in S.alive(battle, me["side"]) if K.allowed(me, u, skill(sid)["cast"])]
            if not ours:                                           # 只对敌人放的，由带着的人在开战时给
                me["triggers"] += [{**t, "src": None, "gives": [(Q.FOES, {**add, "harmful": True}) for _, add in t["gives"]]} for t in triggers(sid) if t["when"] == Q.START]
            for u in ours:
                have = {t.get("key"): t for t in u["triggers"]}
                for t in triggers(sid):
                    if t["key"] not in have:
                        u["triggers"].append({**t, "src": [me["order"]] if aura else None})
                    elif aura and have[t["key"]]["src"]:
                        have[t["key"]]["src"].append(me["order"])


def opening(battle, skill, rules, rng, triggers=lambda sid: (), first=None):
    """开战。triggers：被动 → 触发效果（note.read）；first：哪一方先制。满血、满 EP 的跟着新上限满，没满的不变，上一场剩下的比原上限多（"over"）就接着那么多；行动顺序按加成后的 SPD 重排。"""
    for u in battle["units"].values():
        u["opening"] = [x for x in u["opening"] if rng.random() * 100 < x["chance"]]
    _distribute(battle, skill, triggers)
    full = {(o, key): u[key] == u["attrs"][top] for o, u in battle["units"].items() for key, top in LIMITS}
    instant = []
    for me, unit, add, aura in _grants(battle, skill):
        if not _takes(me, unit, add, rules, rng):
            continue
        if _stays(add):
            _attach(me, unit, add, aura)
        else:
            instant.append((unit, add))
    for o, u in battle["units"].items():
        over = u.pop("over", {})
        S.change(u, **{key: over.get(key) or full[o, key] * u["attrs"][top] for key, top in LIMITS})
    shifts = dict.fromkeys(battle["units"], 0)
    for unit, add in instant:
        if add["case"] in E.RESOURCES:
            E.resource(unit, add, spare=True)
        elif add["case"] in E.DELAYS:
            shifts[unit["order"]] += add["params"][0] * (1 if add["case"] == E.GAIN_DELAY else -1)
    for when, me, t in [(when, me, t) for when in (Q.START, Q.WHILE) for me in S.alive(battle) for t in me["triggers"]]:      # 看条件的，开场就满足的马上给；带当场效果的等第一手结束
        if Q.ready(me, t, when) and all(_stays(add) or when == Q.START and add["cures"] for _, add in t["gives"]) and rng.random() * 100 < t["chance"]:
            t["on"], t["times"] = True, t["times"] - (t["times"] > 0)
            for unit, add in [(u, add) for to, add in t["gives"] for u in Q.targets(battle, me, to)]:
                if add["cures"]:                                   # 「戦闘開始時、敵全体の領域を解除」
                    ST.attach(unit, add)
                elif _takes(me, unit, add, rules, rng):
                    _attach(me, unit, add, False)
                    for s in unit["status"]:                       # 表里给了的数值也跟着载体
                        if s["id"] in add.get("parts", ()) and s["params"][0] == add["params"][0] and not s["bound"]:
                            s["bound"] = add["id"]
    spds = {o: u["attrs"][S.SPD] for o, u in battle["units"].items() if u["hp"] > 0}
    if first:                                                      # 先制的一方全员动完才轮到另一方（自定）
        last = max(T.delay(T.INIT_TARRY, spd) + shifts[o] for o, spd in spds.items() if battle["units"][o]["side"] == first)
        shifts = {o: shift + (battle["units"][o]["side"] != first) * (max(0, last) + 1) for o, shift in shifts.items()}
    battle["line"] = T.start(spds, shifts)


def rejoin(battle, skill, revived, expired, rules, rng):
    """一手结束：指挥者倒下的收走（别人也在给同一个的换成别人的），和复活的人（Order）有关的补回来，被限时的、看条件的顶替过的（expired：到期、收回的 {(Order, 状态)}）也补回来。返回 {Order: 变化}。"""
    units = battle["units"]
    had = {u["order"]: {key: u[key] for key, _ in LIMITS} for u in S.alive(battle)}
    out = {u["order"]: ST.remove(u, lambda s: s["aura"] and units[s["src"]]["hp"] <= 0) for u in S.alive(battle)}
    lost = {(o, s["id"]) for o, changes in out.items() for _, s in changes} | expired
    for me, unit, add, aura in _grants(battle, skill) if lost or revived else ():
        due = unit["order"] in revived or aura and me["order"] in revived or (unit["order"], add["id"]) in lost
        lasting = _stays(add) and not add["cap"] and add["params"][0] == 0 and add["chance"] == 100
        if due and lasting and _takes(me, unit, add, rules, rng):
            out[unit["order"]] += _attach(me, unit, add, aura)
    for o, now in had.items():                                     # 换了一份的，中间上限变小截掉的还回来（不算回复）
        units[o].update({key: min(now[key], units[o]["attrs"][top]) for key, top in LIMITS})
    return {o: changes for o, changes in out.items() if changes}
