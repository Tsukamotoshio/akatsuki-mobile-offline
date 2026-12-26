"""战斗里客户端发来的命令。规则在 services/battle（turn 一回合），从开战到收尾的流程在 services/battle_flow。
协议见本地 docs/mobile/07-进度与实施手册.md 第 9 节。会话里有 FIGHT 的还在打，或者连续战停在两战之间；分出胜负的那一手去掉它（输了还能续战的留着）。
"""
import json
import logging
import random

from ..ids import C_BACKPACK, C_BATTLE, S_BATTLE
from ..proto import MODULES
from ..services import achievement_count as AN
from ..services import bag
from ..services import battle_flow as BF
from ..services import battle_guide as BG
from ..services import currency
from ..services import resume as RS
from ..services.battle import damage, start, state, turn
from ..services.battle import skill as K

M = MODULES["battle"]
FIGHT = start.FIGHT
COUNTED = ("scraft", "arts", "dispel", "ko", "kill", "cure", "eat")   # 记进成就的
FREE_LEVEL = 5                                                     # 分隊レベル到这里为止续战不要 BC
log = logging.getLogger(__name__)
_rng = random.Random()


def fighting(session):
    return bool(start.running(session))


def waiting(session):
    """连续战赢了一战，下一战排好了还没开场。"""
    return bool((session.get(FIGHT) or {}).get("waiting"))


def ours(session):
    return bool(session.get(FIGHT))


def subscribe(events):
    events.on("battle_opened", lambda ctx, booked: BG.opened(ctx))


def register(router, rng=None, rules=None):
    rng = rng or _rng

    def route(name, when=fighting):
        def wrap(fn):
            @router.route(S_BATTLE, M.up[name])
            def handler(ctx, rpc):
                if not when(ctx.session):                          # 重复的、迟到的
                    log.info("没有在打，不管 %s", name)
                    return
                act = moves(ctx, ctx.state(FIGHT))
                fn(ctx, act, rpc.s32[0] if rpc.s32 else [], [json.loads(s) for s in rpc.strs[0]] if rpc.strs else [])
                if act.seen or any(act.tally.values()):
                    ctx.emit_each("count", what={key: act.tally[key] for key in COUNTED})
                    ctx.emit_each("combat", what={"sbreak": act.tally["sbreak"], "evade": act.tally["counter"], "disarm": act.tally["dispel"]}, seen=act.seen)
            handler.__qualname__ = "battle." + name
            return fn
        return wrap

    def moves(ctx, battle):
        def settle(won):
            """won：None 是撤退了。输了的留着，玩家可能续战；放弃的话 107 收尾时清掉。"""
            log.info("战斗结束：%s，%d 手", won or "撤退", battle["turns"])
            if won == state.PLAYER and battle["info"]["has_next"]:
                BF.follow(ctx, battle)
                return ["true", "null", "[]"]                      # 没有奖励，客户端不出结算画面，直接发 107
            if won == state.ENEMY and battle["info"]["continue"]:
                battle["lost"] = True
            else:
                ctx.put(FIGHT, None)
            return BF.over(ctx, battle)

        return turn.Turn(battle, lambda sid: K.load(ctx.design, sid), rules or damage.load(), rng, BF.sender(ctx), settle)

    @route("StartBattle")
    def start_battle(ctx, act, ints, strs):
        """客户端收到 229 就发，开场已经推过了。"""

    @route("OpeningSkill")
    def opening(ctx, act, ints, strs):
        act.opening()

    @route("StartTurn")
    def start_turn(ctx, act, ints, strs):
        if not waiting(ctx.session):
            act.start(BG.before_turn(ctx, act))

    @route("RequestAction")
    def request_action(ctx, act, ints, strs):
        if act.expects():
            act.act(ints[0] if ints else turn.MANUAL)

    @route("Attack")
    def attack(ctx, act, ints, strs):
        casters, targets, skill, at = strs                         # Order 都加了 1
        if act.expects(int(casters[0]) - 1):
            BG.before_strike(ctx, act, K.load(ctx.design, int(skill)))
            act.attack([int(o) - 1 for o in targets], int(skill), (at["x"], at["y"]))

    @route("Use")
    def use(ctx, act, ints, strs):
        """リュックサック里的道具，按格子扣（文本 4706）。格子对不上的也要回 203，客户端才不会停住，只是不生效。"""
        (slot, iid), (casters, targets, at) = ints, strs
        item = K.item(ctx.design, iid)
        if not item:
            log.warning("%d 不是战斗道具，没有处理", iid)
        if not item or not act.expects(int(casters[0]) - 1):
            return
        equipped = bag.equipped_slots(ctx.session.get("orbments"))
        key, rec = bag.find(ctx.session, slot)
        held = not act.battle.get("no_items") and rec and bag.key_iid(key) == iid and bag.bag_of(rec, equipped) == bag.BAG_DUNGEON
        if not held:
            log.warning("道具 %d 不在リュック的格子 %d 里，这次不生效", iid, slot)
        done, kept = act.use([int(o) - 1 for o in targets], item if held else {**item, "adds": []}, (at["x"], at["y"]))
        if done:
            act.tally["cure"] += any(a.get("cures") for a in item["adds"])
            act.tally["eat"] += iid in AN.dishes(ctx.design)
        if not done or kept:
            return
        s = {"items": ctx.state("items", {})}                      # 这一手可能打赢、发了奖励，出完手才取工作副本
        _, changes = bag.take_slot(s, slot, 1, equipped)
        ctx.put("items", s["items"])
        u32, u64, texts = bag.change_rpcs({**s, "backpack_buys": ctx.state("backpack_buys", {}), "ship_bonus": ctx.session.get("ship_bonus")}, changes, equipped)
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=texts)

    @route("Spell")
    def spell(ctx, act, ints, strs):
        if act.expects(ints[0] - 1):
            act.spell(ints[1], (strs[0]["x"], strs[0]["y"]))

    @route("SBreak")
    def sbreak(ctx, act, ints, strs):
        act.sbreak(ints[0] - 1)

    @route("Move")
    def move(ctx, act, ints, strs):
        if act.expects(ints[0] - 1):
            act.move(ints[1:3])

    @route("Wait")
    def wait(ctx, act, ints, strs):
        if act.expects():
            act.wait()

    @route("RolesHpRecord")
    def hp_record(ctx, act, ints, strs):
        """客户端报的血量，这里自己有账，不用。"""

    @route("Retreat")
    def retreat(ctx, act, ints, strs):
        if act.expects():
            act.retreat()

    @route("Continue", when=ours)
    def go_on(ctx, act, ints, strs):
        """コンティニュー：BC 按 progressive_price 一次比一次贵，有价格的次数用完就不能再续；分隊レベル 5 以下不要 BC（文本 9510）。"""
        if fighting(ctx.session):                                  # 重复的
            return
        times = ctx.state(FIGHT).get("again", 0) + 1
        price = (ctx.design.row("progressive_price", times) or {}).get("_continue_price")
        purse = {"currencies": ctx.state("currencies", {})}
        paid, updates = (True, []) if (ctx.session.get("player_lv") or 1) <= FREE_LEVEL else currency.spend(purse, [(currency.BC, price or 0)])
        if not price or not paid:                                  # 客户端按同样的规则锁着按钮
            log.warning("第 %d 次续战不行：价格 %s", times, price)
            return ctx.send(C_BATTLE, u32=[[M.down["Error"]], []], s32=[[M.errno["DataNotMatch"]]], strs=[[]])
        act.again()
        ctx.put(BF.RESULT, None)
        ctx.put(BF.IN, True)
        ctx.put(RS.NOW, True)                                      # BC 扣了，这时断线也要能接着打
        for update in updates:
            index, u32, s32, strs = currency.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    @router.route(S_BATTLE, M.up["EndReward"])
    def end_reward(ctx, rpc):
        """玩家点完了结算，或者输了不续战。连续战赢了一战的，接着开下一战。"""
        if not fighting(ctx.session):
            return BF.closed(ctx)
        if not waiting(ctx.session):                               # 重复的
            return
        ctx.send(C_BATTLE, u32=[[M.down["EndReward"]], []], s32=[[]], strs=[[]])
        ctx.state(FIGHT).pop("waiting")
        BF.announce(ctx)

    @router.route(S_BATTLE, M.up["ForceQuitBattle"])
    def force_quit(ctx, rpc):
        """「緊急脱出」：还在打的算输，已经分出胜负的收尾，客户端收到应答就重启。"""
        battle = start.running(ctx.session)
        ctx.put(FIGHT, None)
        ctx.put(BF.QUIT, True)
        BF.force_quit(ctx, battle)
        ctx.send(C_BATTLE, u32=[[M.down["ForceQuitBattle"]], []], s32=[[]], strs=[[]])
