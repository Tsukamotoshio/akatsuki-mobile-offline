"""一场战斗从开到收的流程，每种来源都一样的部分。各玩法直接调 begin 开战；自己的奖励、记账、收尾订阅
battle_opened / battle_over / battle_closed（core/events），按 booked["source"] 认出自己的。

  begin   开战：备好我方名单、站位、接着上一场的血量，拼好战斗状态，推 229 和 201
  follow  连续战赢了一战，排好下一战
  over    分出胜负：发经验和货币，返回 202 的字符串
  closed  玩家点完结算（107）
  force_quit  強制終了
  forfeit     断线后放弃了、接不下去的一场

会话里的键：FIGHT 正在打的状态；IN 正在打；BOOKED 这一场的敌人（连续战是几战合起来的），到 107 为止；RESULT 打完了还没点完的结果；
CONDITION 地城里上一场打完时每人的血量、EP、CP。敌人编成里有 "kits" 的（試練の道、武術大会）双方都是定好的，没有奖励画面。
"""
import json
import logging
import random

from ..ids import C_BATTLE, C_STATUS
from ..proto import MODULES
from . import battle_reward as BR
from . import guild
from . import dungeon as DG
from . import dungeon_battle as DB
from . import level as LV
from . import resume as RS
from .airship import behaviors
from .airship_session import battle_bonus
from .battle import bonus, damage, final, note, passive, start, state, turn
from .battle import skill as K
from .battle.hero import Heroes
from .battle.status import APPEND, REMOVE, SYNC, TICK, USE
from .craft import Crafts, craft_data
from .gifts import give
from .rewards import Rewards
from .role_data import RoleData, instances, sync_role_message
from .role_sync import messages as role_messages
from .role_sync import push as push_roles

M = MODULES["battle"]
FIGHT, CONDITION = start.FIGHT, start.CONDITION
IN, BOOKED, RESULT = "in_battle", "battle_mobs", "battle_result"
QUIT = "_quitting"                                   # 強制終了了，客户端正在重启，别再推消息
WON, LOST, FLED = "won", "lost", "fled"
# 秒：客户端收到 209 之后关掉战斗、切回原处要一会儿
BACK, HEAL, LEVELS = 1.5, 2.5, 5.0
log = logging.getLogger(__name__)
_rng = random.Random()


def sender(ctx):
    def send(cmd, ints, strs):
        if cmd in (SYNC, APPEND, REMOVE, TICK, USE):                          # 状态池归另一个模块，参数在 u32
            ctx.send(C_STATUS, u32=[[cmd], ints], strs=[strs])
        else:
            ctx.send(C_BATTLE, u32=[[cmd], []], s32=[ints], strs=[strs])
    return send


# ---- 开战 ----
def begin(ctx, spec, side=None):
    """spec：敌人编成（services/dungeon_battle.spec），"cp" 是没打过的人开场的 CP，"next" 是连续战后面的几战。
    side：来源自己定好的我方 {"starters", "bench": [(角色, uid)], "slots", "kits", "condition"}，不给就是主编成。
    返回开成没有；没开成的什么都不留（不然一直「战斗中」，以后都开不了战）。"""
    drop(ctx)
    if not RS.in_dungeon(ctx.state(DG.RUN)):
        ctx.put(CONDITION, None)
    waves = [spec, *spec.get("next", ())]
    booked = DB.whole(waves)

    def start_it():
        ctx.put(IN, True)
        ctx.put(BOOKED, booked)
        ctx.put(FIGHT, prepare(ctx, waves, 0, {"condition": ctx.state(CONDITION) or {}, **(side or main_side(ctx))}))
        announce(ctx)
        return True

    if not ctx.attempt("开战", start_it):
        return False
    ctx.emit_each("battle_opened", booked=booked)
    return True


def open_story(ctx, trigger):
    """剧情触发器开的战斗：编成在 rules/story_battles.json。"""
    if ctx.state(IN):                                              # 触发之后隔了一会儿才到这里，可能已经开了
        return
    row = ctx.design.row("trigger", trigger) or {}
    spec = DB.story(ctx.design, int(trigger), row.get("_aBattleMobGroup"), row.get("_aBattleScene") or DG.BATTLE_SCENE, DB.rules(DB.STORY))
    if spec:
        begin(ctx, spec, guest_side(ctx, spec["guests"]) if spec["guests"] else None)
    else:
        log.warning("剧情战斗 %s 没有编成，不开", trigger)


def guest_side(ctx, guests):
    """剧情自己的队伍（角色表 9000x，序章的エステル他）：{"roles": [角色], "quartz": {格: 物品}}。等级由角色的等级组定。
    客户端开战拿它手上的主编成当我方，所以先把整套角色换成这几个人，打完 closed 再换回来。"""
    design, s = ctx.design, {"roles_owned": guests["roles"], "deploy": guests["roles"]}
    s["orbments"] = {uid: {"iids": guests["quartz"]} for _, uid, _ in instances(s)}
    ctx.defer(lambda: [*role_messages(design, s), *LV.messages(design, s)])
    members = [(rid, uid) for _, uid, rid in instances(s)]
    return {"starters": members, "bench": [], "condition": {}, "kits": start.kits(design, RoleData(design), s, members, Crafts(design), craft_data(design, s))}


def drop(ctx):
    """这一场不打了。"""
    for key in (IN, BOOKED, RESULT, FIGHT):
        ctx.put(key, None)


def main_side(ctx):
    run = ctx.state(DG.RUN)
    starters, bench = DG.members(ctx.session, run if RS.in_dungeon(run) else None)        # 通关了还没离开的不算
    return {"starters": starters, "bench": bench, "slots": ctx.session.get("deploy_slots")}


def announce(ctx):
    battle = ctx.state(FIGHT)
    turn.begin(sender(ctx), battle, start.battle_input(battle))


def prepare(ctx, waves, n, side):
    """第 n 战（从 0 数）的状态。"""
    design, spec, first = ctx.design, {**waves[0], **waves[n]}, len(side["starters"])
    place = start.deployment(side.get("slots"), first + len(side["bench"]), len(spec["roles"]), spec.get("cells"))
    sheet, crafts = Heroes(design), Crafts(design)
    kits = side.get("kits") or start.kits(design, RoleData(design), ctx.session, side["starters"] + side["bench"], crafts, craft_data(design, ctx.session))
    everyone = start.heroes(design, sheet, kits, side["condition"], spec.get("cp", 0), place, 0, crafts)
    start.support(design, everyone, guild.skills(design, ctx.session.get(guild.KEY)))
    place = start.settle(design, place, spec["roles"], len(everyone))
    pierce = spec.get("odds", 100) if 0 < spec.get("pierce", 0) <= n + 1 else 0
    if "kits" in spec:
        enemies = start.heroes(design, sheet, spec["kits"], {}, 0, place, len(everyone), crafts, state.ENEMY)
    else:
        enemies = start.mobs(design, spec["roles"], spec["uids"], spec["lv"], place, len(everyone), pierce, spec.get("only", 0), spec.get("tough", 0), spec.get("hp", 0))
    battle = start.create(everyone[:first], everyone[first:], enemies, design.row("mob_group", spec["group"]), spec, place, n + 1, len(waves))
    battle["waves"], battle["slots"] = waves, side.get("slots")
    for i, (who, text, leaders) in enumerate(spec.get("notes", ())):
        note.attach(design, battle, who, text, "rule-%d" % i, leaders)
    if "ai_skill" in spec:
        battle["ai_skill"] = spec["ai_skill"]
    if "final" in spec:
        final.arm(design, battle, spec["final"])
    rules = damage.load()
    battle["info"]["retreat_rate"] = rules["retreat"]
    battle["pool"] = bonus.pool(design, rules)
    battle["bonus"] = [bonus.roll(battle["pool"], _rng) for _ in battle["bonus"]]
    if spec.get("unarm"):
        start.unarm(design, battle)
    passive.opening(battle, lambda sid: K.load(design, sid), rules, _rng, lambda sid: note.read(design, sid),
                    first=passive.FIRST.get(battle["info"]["combat_state"]))
    if "harden" in spec:
        start.harden(battle, *spec["harden"])
    if side.get("kits"):
        battle["roles"] = {kit["role"]["uid"]: start.role_data(kit) for kit in side["kits"]}
    log.info("开战（%d / %d）：我方 %s，敌人 %s（Lv%s）", n + 1, len(waves), [(u["role"], u["hp"]) for u in everyone], [(u["role"], u["hp"]) for u in enemies], spec["lv"])
    return battle


def follow(ctx, battle):
    """连续战赢了一战：排好下一战，等客户端发 107 再开场。血量、EP、CP 接着上一战的（wiki 連続迎撃戦），状态不带；续战次数客户端收到 201 就从 0 数，这里也是。"""
    ours = [(u["role"], u["uid"]) for _, u in sorted(battle["units"].items()) if u["side"] == state.PLAYER]
    side = {"starters": ours, "bench": [(u["role"], u["uid"]) for u in battle["bench"]], "condition": start.condition(battle), "slots": battle["slots"]}
    after = prepare(ctx, battle["waves"], battle["info"]["now_wave"], side)
    ctx.put(FIGHT, {**after, "ko": battle.get("ko", False), "sepith": battle.get("sepith", 0), "waiting": True})


# ---- 分出胜负 ----
def _how(battle):
    """双方都还站着是撤退。"""
    return {state.PLAYER: WON, state.ENEMY: LOST}.get(state.winner(battle), FLED)


def over(ctx, battle):
    """返回 202 的字符串。"""
    booked, how = ctx.state(BOOKED) or {}, _how(battle)
    result = {"how": how, "damage": state.score(battle)}
    ctx.put(IN, None)
    ctx.put(RESULT, result)
    if RS.in_dungeon(ctx.state(DG.RUN)) and how != LOST:
        ctx.put(CONDITION, start.condition(battle))
    reward = {"items": {}, "sepiths": {}, "exps": {}, "death": 0}
    if booked.get("guests"):                                       # 不是自己的人，没有报酬；客户端还是要每人两项
        reward["exps"] = {str(order): [{"old_lv": 1, "new_lv": 1, "exp": 0}] * 2 for order, u in start.members(battle).items() if u["side"] == state.PLAYER}
    elif how == WON and "kits" not in booked:
        reward, result["levels"] = ctx.attempt("战斗奖励", earn, ctx, battle) or (reward, 0)
    ctx.emit_each("battle_over", booked=booked, battle=battle, how=how, reward=reward)
    return ["true" if how == WON else "false", json.dumps(None if "kits" in booked else reward, separators=(",", ":")), "[]"]


def earn(ctx, battle):
    """经验、货币（services/battle_reward）。返回 (202 的 Reward, 一共升了几级)。"""
    design = ctx.design
    lucky = sum(n for wave in battle["waves"] for _ in wave["roles"] for chance, n in guild.sepith(design, ctx.session.get(guild.KEY)) if _rng.random() * 100 < chance)      # 公会技术：每个敌人掷一次
    battle["sepith"] = battle.get("sepith", 0) + lucky
    exp, money = BR.earned(design, Rewards(design.table("giftbox"), design.table("itemdrop")), battle, damage.load()["gift_chance"], _rng)
    exp_pct, sepith_pct = battle_bonus(design, ctx.session)
    exp = exp * (100 + exp_pct) // 100
    money.update({t: n * (100 + sepith_pct) // 100 for t, n in money.items() if t in BR.SEPITH})
    s = {**ctx.session, "role_lv": ctx.state("role_lv", {})}
    levels = BR.level_up(design, s, battle, exp)
    ctx.put("role_lv", s["role_lv"])
    give(ctx, {"currency": money})
    if RS.in_dungeon(ctx.state(DG.RUN)):
        work = ctx.work((DG.RUN,))
        DG.add_loot(work, {"currency": money})
        ctx.put_work(work)
    up = {uid: new - old for _, uid, _, old, new in levels if new > old}
    if up:
        ctx.emit("count", what={"level_up": sum(up.values())})
        index, u32, strs = sync_role_message(design, s, up, behaviors(s))           # 结算画面的属性增量 = 角色现在的数值 − 开战时的
        ctx.send(index, u32=u32, strs=strs)
    log.info("战斗奖励：经验 %d，货币 %s，升级 %s", exp, money, up)
    return BR.result_json(exp, money, levels), sum(up.values())


# ---- 点完了结算 ----
def closed(ctx):
    """107。输了没续战的也走这里。"""
    ctx.send(C_BATTLE, u32=[[M.down["EndReward"]], []], s32=[[]], strs=[[]])
    result, booked = ctx.state(RESULT), ctx.state(BOOKED) or {}
    if not result:                                                 # 重复的
        return
    drop(ctx)                                                      # 留着等续战的，不要了
    LV.release(ctx)
    ctx.emit_each("battle_closed", booked=booked, result=result)
    if result["how"] == LOST:
        ctx.put(CONDITION, None)
    if result["how"] == LOST or booked.get("guests"):                # 客户端把打完的血量写回了队伍，重推角色就按满血重建；客串的人也这时换回来
        ctx.after(HEAL, lambda later: _refresh(later, bool(booked.get("guests"))), key="roles")
    elif result.get("levels"):
        ctx.after(LEVELS, lambda later: _refresh(later, True), key="roles")


def _refresh(ctx, levels):
    if not ctx.session.get(IN):                                    # 这中间又开了一场就不推
        push_roles(ctx, orbments=False, levels=levels)


def force_quit(ctx, battle):
    """「緊急脱出」：还在打的算输；已经分出胜负、没等到 107 的只补收尾。什么都不推，客户端马上重启。battle：还在打的，没有是 None。"""
    if battle:
        over(ctx, battle)
        ctx.state(RESULT)["how"] = LOST
    closed(ctx)
    ctx.out.clear()


def forfeit(ctx, battle):
    """断线后放弃了、接不下去的一场：打到哪算哪。只有自己记账的（双方都是定好的）要知道。"""
    booked = DB.whole(battle["waves"])
    if "kits" in booked:
        ctx.emit_each("battle_over", booked=booked, battle=battle, how=_how(battle), reward={})
