"""开战：拼一场战斗的状态，和发给客户端的 BattleInput（201 开场、214 续战都用它）。纯函数。

battle 在 state.create 的基础上加：
  "bench"：替补（不进战场，占 Order，回血时要带着）；"bonus"：AT 奖励的几格，"pool"：会出现哪些（bonus.py）；"turns"：到第几手；"ready"：这一手问过 109、还没行动；"lost"：我方全倒，在等玩家选不选续战；"again"：续战过几次；"ko"：我方有人倒下过；"ai_skill"：这一场敌人用招式的机会，没有就按 rules；"sbreak"：抢 S 插到队首、还没出手的 Order；
  "place"：{Order: {"position", "direction"}} 开场站位；"info"：BattleInput 里开场定下就不变的部分。
"""
from ..role_data import instances
from ..star_stone import Stones
from . import bonus as B
from . import ground
from . import line
from . import master
from . import mob
from . import modifier as M
from . import passive
from . import skill as K
from . import state as S
from . import status as ST
from . import timeline as T
from . import trigger as Q
from .damage import ELEMENT
from .turn import point, updates

RESIST = 50
TOUGH = 2
FIGHT = "fight"                                                    # 进行中的战斗在会话里的键
HP, EP, CP = "1", "3", "5"                                         # condition 的键（RoleAttribute）


def heroes(design, builder, sheet, session, members, condition, cp, place, first, crafts, book):
    """我方单位。members：[(角色, uid)]；builder / sheet / crafts：RoleData、Heroes、Crafts；book：craft_data；condition：上一场打完的 {uid: {"1" 血量, "3" EP, "5" CP}}，没有的按满血、cp。"""
    by_uid = {uid: rid for _, uid, rid in instances(session)}
    out, stones = [], Stones(design)
    for order, (rid, uid) in enumerate(members, first):
        data = builder.build(session, rid, uid, by_uid)
        row, now = design.row("role", rid), condition.get(uid) or {}
        numbers = sheet.sheet(data, ((session.get("star_plates") or {}).get(uid) or {}).get("attr_sum_list"))
        unit = S.unit(S.PLAYER, uid, rid, data["level"], numbers.attrs, _cell(place, order), cp=now.get(CP, cp), element=row["_element"], size=row["_size"], atk=row["_commonAtk"],
                      skills=K.known(design, row, data, crafts, book), passives=passive.of_hero(design, row, data, crafts, book), counter=row["_counter"],
                      master=master.abilities(design, data["quartz"][0]), bare=numbers.base, resist=ST.resistance(design, row))
        learned = [now or sid for sid, now in K.visible(design, row, data, crafts, book)]
        taken = {add["id"] for given in (*(K.load(design, sid) for sid in unit["passives"]), *unit["opening"]) for add in given["adds"]}
        triggers, opening = line.of_hero(design, stones.line_rows(session, uid, row["_roleGroup"], learned), taken)
        unit["triggers"] += triggers
        unit["opening"] += opening
        S.change(unit, hp=now.get(HP, unit["hp"]) - unit["hp"], ep=now.get(EP, unit["ep"]) - unit["ep"])
        out.append(unit)
    return out


def mobs(design, roles, uids, lv, place, first, pierce=0, only=0, tough=0, hp=0):
    """pierce：无视我方护盾的概率；only：别的属性打过来的有效率都是 RESIST（自定，和表里有耐性的敌人一样）；tough：这一项防御乘 TOUGH（自定）；hp：血量固定是这么多。关卡说明里的规则，见 services/dungeon_battle.stage_rules。"""
    out = []
    for order, (rid, uid) in enumerate(zip(roles, uids), first):
        row = design.row("role", rid)
        attrs = mob.attrs(row, lv, design.row("element_effect", row["_elementEffect"]))
        table = dict(attrs)
        attrs.update({ELEMENT + i: RESIST for i in range(1, 8) if only and i != only})
        attrs.update({tough: attrs[tough] * TOUGH} if tough else {})
        attrs.update({S.MAX_HP: hp} if hp else {})
        out.append(S.unit(S.ENEMY, uid, rid, lv, attrs, _cell(place, order), element=row["_element"], size=row["_size"], atk=row["_commonAtk"], skills=K.of_mob(design, row), passives=passive.of_mob(design, row), counter=row["_counter"],
                          resist=ST.resistance(design, row)))
        out[-1]["table"] = table                                    # 客户端按角色表自己算的，不一样的由第一手的 224 补
        out[-1]["triggers"] += [Q.make(Q.STRIKE, [(Q.ME, {"case": M.PIERCING, "cases": list(M.SHIELDS)})], chance=pierce)] if pierce else []
    return out


def settle(design, place, roles, first):
    """站位表里敌人的格子按体型重排。first：第一个敌人的 order。"""
    orders = [str(first + i) for i in range(len(roles))]
    spots = ground.spread([_cell(place, o) for o in orders], [design.row("role", r)["_size"] for r in roles], [_cell(place, o) for o in range(first) if str(o) in place])
    return {**place, **{o: {**place[o], "position": {"x": x, "y": y}} for o, (x, y) in zip(orders, spots)}}


def _cell(place, order):
    at = place[str(order)]["position"]
    return at["x"], at["y"]


def create(starters, bench, enemies, group, spec, place, wave=1, of=1):
    """wave、of：连续战的第几战、一共几战；group：mob_group 的行（双方开场加的 CP）；spec：services/dungeon_battle.spec。"""
    for unit in (*starters, *bench, *enemies):
        S.change(unit, cp=group["_plusCpEnemy" if unit["side"] == S.ENEMY else "_plusCpPlayer"])
    battle = S.create(starters, len(bench), enemies)
    if spec.get("type") == S.SCORED:
        for unit in S.alive(battle, S.ENEMY):
            unit["full"] = unit["hp"]
    info = {"type": spec.get("type", 0), "mob_ids": spec["roles"], "mob_uids": spec["uids"], "mob_lv": spec["lv"], "enemy_roles": None, "battle_scene_id": spec["scene"],
            "combat_state": group["_combatState"], "total_mob_ids": spec["roles"], "mob_group_id": spec["group"], "deployment": spec.get("deployment", 0), "trigger_id": spec.get("trigger_id", 0),
            "continue": spec.get("continue", True), "retreat_rate": 0,                   # 成功率由 modules/battle 按 rules 填；0 的话客户端锁住「撤退」
            "now_wave": wave, "max_wave": of, "has_next": wave < of, "dead_disappear": False, "deny_change": True, "can_force_retreat": False}
    return {**battle, "bench": bench, "bonus": [B.EMPTY] * B.SLOTS, "pool": [], "turns": 0, "ready": False, "sbreak": None, "place": place, "info": info}


def running(session):
    """还在打的那一场（连续战里等着开场的下一战也算）；没有、或者已经输了在等玩家选不选续战的是 None。"""
    battle = session.get(FIGHT)
    return battle if battle and not battle.get("lost") else None


def members(battle):
    """{Order: 单位}，带替补。"""
    first = sum(u["side"] == S.PLAYER for u in battle["units"].values())
    return {**battle["units"], **dict(enumerate(battle["bench"], first))}


def condition(battle):
    """我方每人现在的 {uid: {"1" 血量, "3" EP, "5" CP}}，下一场接着用。倒下的剩 1（客户端打完把战斗单位写回队伍时的规则）。"""
    return {u["uid"]: {HP: max(1, u["hp"]), EP: u["ep"], CP: u["cp"]} for u in members(battle).values() if u["side"] == S.PLAYER}


def battle_input(battle):
    """现在这一刻的 BattleInput。"""
    place = {**battle["place"], **{str(o): {**battle["place"][str(o)], "position": point(u["pos"])} for o, u in battle["units"].items()}}
    now = {str(o): {k: u[k] for k in ("hp", "ep", "cp")} for o, u in members(battle).items()}
    return {**battle["info"], "map_deployment": place, "timeline": T.payload(battle["line"]), "at_bonus": [B.payload(b) for b in battle["bonus"]],
            "cost_update": [updates()], "roles_data_update": [updates(now)]}
