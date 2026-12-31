"""剧情战里的教学（rules/tutorials.json 里写了 battle 的）：轮到自己人时开，要用的招式都用过了，战斗就赢了结束。

指引开着时客户端只让点它指的按钮：菜单里的第几行（row），S ブレイク 是第几个人。所以只在用得出那一招的人轮到时开，开之前把 CP / EP 补够；
谁都用不出来、或者开着却用不出来（被封了、换了人）就直接算做完，不然会卡住。
没练完之前敌人打到 1 HP 为止，不会提前倒下。battle["lessons"]：还在教。"""
from . import story
from . import tutorial as TU
from .battle import skill as K
from .battle import start, state
from .battle import status as ST
from .battle import trigger as Q

KEY = "lessons"
KINDS = {"craft": K.CRAFT, "arts": K.ART, "scraft": Q.S_CRAFT}


def _left(ctx, battle):
    skipped = ctx.design.skip_quests
    return [one for one in TU.lessons(ctx.design, ctx.session, battle["info"]["trigger_id"]) if one[0] not in skipped]


def _hold(battle, floor):
    for foe in battle["units"].values():
        if foe["side"] == state.ENEMY:
            foe["floor"] = floor


def opened(ctx):
    """刚开战。上一场没练完的先算做完：9065 开着时客户端不让点格子和敌人。"""
    for qid in TU.interrupted(ctx.session):
        story.play(ctx, "lesson", qid, True)
    battle = ctx.state(start.FIGHT)
    if battle and _left(ctx, battle):
        battle[KEY] = True
        _hold(battle, 1)


def before_turn(ctx, act):
    """客户端报告轮到下一个了，应答之前。返回补给各人的 {Order: {"cp" / "ep": 多少}}。"""
    battle, me = act.battle, state.current(act.battle)
    if not battle.get(KEY) or battle["ready"]:
        return {}
    left, team = _left(ctx, battle), [u for _, u in sorted(battle["units"].items(), key=lambda one: int(one[0])) if u["side"] == state.PLAYER]
    while left and not any(_user(act, u, team, *left[0][1:]) for u in team if u["hp"] > 0):
        story.play(ctx, "lesson", left.pop(0)[0], True)
    if not left and not any(u["spelling"] for u in team):          # 点了 Skip，后面照常打
        battle.pop(KEY)
        _hold(battle, 0)
    if not left or me["side"] != state.PLAYER or me["spelling"]:
        return {}
    qid, use, row, role = left[0]
    user = _user(act, me, team, use, row, role)
    if not user or ST.has(me, *ST.FROZEN) or ST.banned(user, KINDS[use]):
        if TU.running(ctx.session, qid):
            story.play(ctx, "lesson", qid, True)
        return {}
    story.play(ctx, "lesson", qid)
    key = "ep" if use == "arts" else "cp"
    price = K.S_CRAFT_CP if use == "scraft" else max(K.cost(me, skill)[1] for skill in _menu(act, me, use))
    return {user["order"]: {key: price - user[key]}} if user[key] < price else {}


def _user(act, me, team, use, row, role):
    """轮到 me 时，照指引点下去出手的是谁；点不到东西是 None。"""
    if use != "scraft":
        return me if role in (0, me["role"]) and len(_menu(act, me, use)) >= row else None
    who = team[row - 1] if len(team) >= row else None
    return who if who and who["hp"] > 0 and any(K.is_scraft(act.skill(s)) for s in who["skills"]) else None


def _menu(act, unit, use):
    """菜单打开时那一页：クラフト，或者对敌人用的アーツ。"""
    skills = [s for s in map(act.skill, unit["skills"]) if Q.kind(s) == KINDS[use]]
    return [s for s in skills if s["select"] & K.FOE] if use == "arts" else [s for s in skills if not K.is_scraft(s)]


def before_strike(ctx, act, skill):
    """自己人要出手了：S クラフト客户端不报告，这里算做完；最后一样用出来，打完这一下战斗就结束。"""
    battle, me = act.battle, state.current(act.battle)
    if not battle.get(KEY) or me["side"] != state.PLAYER:
        return
    left = _left(ctx, battle)
    if left and left[0][1] == "scraft" and K.is_scraft(skill):
        story.play(ctx, "lesson", left.pop(0)[0], True)
    if not left and (me["spelling"] or K.is_scraft(skill)):
        battle.pop(KEY)
        _hold(battle, 0)
        battle["last_blow"] = True
