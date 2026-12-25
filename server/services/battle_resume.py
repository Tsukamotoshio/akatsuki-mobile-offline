"""断线续玩里战斗的那一半：把掉线时的那一场推给客户端，或者放弃它。什么时候存、存什么见 services/resume。"""
import json
import logging

from . import battle_flow as BF
from . import resume as RS
from .battle import modifier, start, state, status, turn
from .strength import roles

log = logging.getLogger(__name__)


def condition(ctx):
    """地城里我方每人的血量、EP、CP {uid: {属性: 值}}：正在打的，或者上一场打完时的，还没打过是空的。"""
    fight = ctx.state(BF.FIGHT)
    return start.condition(fight) if fight and not fight.get("lost") else ctx.state(BF.CONDITION) or {}


def units(design, session, fight):
    """全部战斗单位。能力值客户端按表算，这里只给现值和被状态改了的。"""
    given = {**fight.get("roles", {}), **{data["uid"]: data for data in fight["info"]["enemy_roles"] or ()}}
    lost = [(u["role"], u["uid"]) for u in start.members(fight).values() if u["side"] == state.PLAYER and not given.get(u["uid"])]
    given.update((data["uid"], data) for data in roles(design, session, lost))
    out, there = [], {u["order"] for u in state.on_field(fight)}               # 倒下的敌人给了上场就又站在原地
    for order, u in sorted(start.members(fight).items()):
        ours = u["side"] == state.PLAYER
        base = given.get(u["uid"]) or {"id": u["role"], "uid": u["uid"], "level": u["lv"]}
        base = base if ours else {**base, "attribute": RS.MOB_DEFAULTS}
        changed = {str(a): v for a, v in u["attrs"].items() if v != u.get("table", u["raw"]).get(a)}
        base = {**base, "attribute": {**(base.get("attribute") or {}), **changed}, "item_range": u["traits"].get(modifier.ITEM_RANGE, 0), "retreat_rate": modifier.retreat(u)}
        out.append(RS.unit(order, base, RS.PLAYER if ours else RS.ENEMY, order in there, u["hp"], ep=u["ep"], cp=u["cp"],
                           max_hp=u["attrs"][state.MAX_HP], max_ep=u["attrs"][state.MAX_EP], spelling=u["spelling"], flags=status.flags(u),
                           tarry=[(*divmod(key, 100), rate) for key, rate in u["rates"].items()]))
    return out


def go_on(ctx):
    """接着打：状态池、房主标记（和开场一样，见 services/battle/turn.begin）、214。拼不出来就放弃这一场，返回 False。"""
    fight = ctx.state(BF.FIGHT)

    def push():
        statuses = json.dumps(status.pools(fight["units"].values()), separators=(",", ":"))
        strings = RS.resume_strings(units(ctx.design, ctx.session, fight), start.battle_input(fight), state.score(fight), fight.get("again", 0), fight["sbreak"] is not None)
        send = BF.sender(ctx)
        for text in ("1", statuses):
            send(status.SYNC, [], [text])
        send(turn.SHOW_LOADING, [turn.ROOM_MAKER], [])
        for texts in (RS.PIECES, strings):
            send(RS.RESUME, [], texts)
        log.info("续战：敌人 %s", [u["role"] for u in fight["units"].values() if u["side"] == state.ENEMY])
        return True

    if ctx.attempt("续战", push):
        return True
    give_up(ctx, fight)
    BF.drop(ctx)
    return False


def give_up(ctx, fight=None):
    """放弃：这一场不算，双方都是定好的（試練の道、武術大会）按打到哪算哪。fight 不给就是存下的那一场。"""
    fight = fight or RS.thaw(ctx.state(RS.KEY) or {"state": {}}).get(BF.FIGHT)
    if fight:
        BF.forfeit(ctx, fight)
    RS.drop(ctx)
