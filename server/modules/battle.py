"""战斗。按来源一个个从旧实现换过来（config 的 new_battle 列着已经换的），一场战斗只归一边：会话里有 FIGHT 的归这里，没有的由旧实现处理。
规则在 services/battle：start 开战、turn 一回合。协议见本地 docs/mobile/07-进度与实施手册.md 第 9 节。

开战：来源模块调桥的开战函数（旧实现照旧记账，不推开场），再发 battle_open 事件；这里推 229 和 201。
结束：分出胜负的那一手把血量交回旧实现、由它发奖励；会话里的 FIGHT 去掉，之后的 115、107 归旧实现收尾。
"""
import json
import logging
import random

from ..ids import C_BATTLE, C_STATUS, S_BATTLE
from ..proto import MODULES
from ..services.battle import bonus, damage, note, passive, start, turn
from ..services.battle import skill as K
from ..services.battle.hero import Heroes
from ..services.battle.status import APPEND, REMOVE, SYNC, TICK, USE
from ..services.craft import Crafts
from ..services.role_data import RoleData

M = MODULES["battle"]
FIGHT = start.FIGHT
log = logging.getLogger(__name__)
_rng = random.Random()


def fighting(session):
    return bool(session.get(FIGHT))


def sender(ctx):
    def send(cmd, ints, strs):
        if cmd in (SYNC, APPEND, REMOVE, TICK, USE):                          # 状态池归另一个模块，参数在 u32
            ctx.send(C_STATUS, u32=[[cmd], ints], strs=[strs])
        else:
            ctx.send(C_BATTLE, u32=[[cmd], []], s32=[ints], strs=[strs])
    return send


def open_battle(ctx, spec, side, cp):
    """side：桥给的我方 {"starters", "bench": [(角色, uid)], "condition", "place"}；cp：没打过的人开场的 CP。"""
    design, place, first = ctx.design, side["place"], len(side["starters"])
    builder, sheet = RoleData(design), Heroes(design)
    everyone = start.heroes(design, builder, sheet, ctx.session, side["starters"] + side["bench"], side["condition"], cp, place, 0,
                            Crafts(design), ctx.legacy["craft_data"]())
    enemies = start.mobs(design, spec["roles"], spec["uids"], spec["lv"], place, len(everyone))
    battle = start.create(everyone[:first], everyone[first:], enemies, design.row("mob_group", spec["group"]), spec, place)
    rules = damage.load()
    battle["pool"] = bonus.pool(design, rules)
    battle["bonus"] = [bonus.roll(battle["pool"], _rng) for _ in battle["bonus"]]
    passive.opening(battle, lambda sid: K.load(design, sid), rules, _rng, lambda sid: note.read(design, sid))
    ctx.put(FIGHT, battle)
    log.info("开战：我方 %s，敌人 %s（Lv%s）", [(u["role"], u["hp"]) for u in everyone], [(u["role"], u["hp"]) for u in enemies], spec["lv"])
    turn.begin(sender(ctx), battle, start.battle_input(battle))


def subscribe(events):
    events.on("battle_open", open_battle)


def register(router, rng=None, rules=None):
    rng = rng or _rng

    def route(name):
        def wrap(fn):
            @router.route(S_BATTLE, M.up[name], when=fighting)
            def handler(ctx, rpc):
                battle = ctx.state(FIGHT)
                fn(battle, moves(ctx, battle), rpc.s32[0] if rpc.s32 else [], [json.loads(s) for s in rpc.strs[0]] if rpc.strs else [])
            handler.__qualname__ = "battle." + name
            return fn
        return wrap

    def moves(ctx, battle):
        def settle(won):
            log.info("战斗结束：%s，%d 手", won, battle["turns"])
            ctx.put(FIGHT, None)
            return ctx.legacy["battle_over"](battle)

        return turn.Turn(battle, lambda sid: K.load(ctx.design, sid), rules or damage.load(), rng, sender(ctx), settle)

    @route("StartBattle")
    def start_battle(battle, act, ints, strs):
        """客户端收到 229 就发，开场已经推过了。"""

    @route("OpeningSkill")
    def opening(battle, act, ints, strs):
        act.opening()

    @route("StartTurn")
    def start_turn(battle, act, ints, strs):
        act.start()

    @route("RequestAction")
    def request_action(battle, act, ints, strs):
        if act.expects():
            act.act(ints[0] if ints else turn.MANUAL)

    @route("Attack")
    def attack(battle, act, ints, strs):
        casters, targets, skill, at = strs                         # Order 都加了 1
        if act.expects(int(casters[0]) - 1):
            act.attack([int(o) - 1 for o in targets], int(skill), (at["x"], at["y"]))

    @route("Spell")
    def spell(battle, act, ints, strs):
        if act.expects(ints[0] - 1):
            act.spell(ints[1], (strs[0]["x"], strs[0]["y"]))

    @route("SBreak")
    def sbreak(battle, act, ints, strs):
        act.sbreak(ints[0] - 1)

    @route("Move")
    def move(battle, act, ints, strs):
        if act.expects(ints[0] - 1):
            act.move(ints[1:3])

    @route("Wait")
    def wait(battle, act, ints, strs):
        if act.expects():
            act.wait()

    @route("RolesHpRecord")
    def hp_record(battle, act, ints, strs):
        """客户端报的血量，这里自己有账，不用。"""

    for name in ("Retreat", "Use", "Continue"):
        @route(name)
        def todo(battle, act, ints, strs, name=name):
            log.warning("战斗请求 %s 还没做，客户端会停在这里", name)
