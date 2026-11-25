"""地城（活动副本）。已接管：GET_LIST 6（6a）、进本 ENTER_DUNGEON 0、楼层建好 BEGIN_TRIGGER 22、重连的 GAME_START 18、撤退 RETREAT 7、
离开 EXIT_DUNGEON 5（6b）、交互 INTERACT 2（敌人开战、门、出口去下一层，6c）。
采掘和破坏箱的奖励、通关结算、断线续玩还没做（6d、6e、6h）。战斗本身还在旧实现（桥 dungeon_battle）。规则和应答格式见 services/dungeon。
旧实现的战斗、物品进リュック都看它自己的地城键：进本、下一层、离开时经桥 dungeon_mirror 同步过去。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6b – 6e、6h。命令号在 sint32 桶。
命令号：proto.MODULES["dungeon"]（从客户端枚举生成）；下行命令号是客户端的常量类 DungeonRpcReplyCmd，用到哪个写哪个。
GET_LIST [实例] → REPLY_LIST 262 [实例] + strs[0] = InstanceListData 列表的 JSON（反汇编手游 ReplyInstanceListHandler：
intargs[0] 是实例、strargs[0] 交给 InstanceListHolder.AccessList，和 PC 同）。副本 → 难度的对应见 services/event_dungeon.SECTIONS。
"""
import logging
import random

from ..core.clock import business_day
from ..ids import C_DUNGEON, C_ENERGY, S_DUNGEON
from ..proto import MODULES
from ..services import dungeon as DG
from ..services import dungeon_battle as DB
from ..services import energy as EN
from ..services import event_dungeon as ED

M = MODULES["dungeon"]
SAVE_KEYS = (DG.RUN,)
REPLY_ENTER, REPLY_NEXT, REPLY_INTERACT, REPLY_REWARD, REPLY_EXIT, REPLY_LIST, REPLY_GAME_START, REPLY_ERROR =     256, 257, 258, 259, 261, 262, 276, 2457
log = logging.getLogger(__name__)
_rng = random.Random()


def _ints(rpc):
    return [int(x) for x in rpc.s32[1]] if len(rpc.s32) > 1 else []


def _error(ctx, code, strs=()):
    ctx.send(C_DUNGEON, s32=[[REPLY_ERROR], [code]], strs=[list(strs)])


def register(router, rng=None):
    rng = rng or _rng

    @router.route(S_DUNGEON, M.up["GET_LIST"])
    def get_list(ctx, rpc):
        args = _ints(rpc)
        instance = args[0] if args else 0
        ctx.send(C_DUNGEON, s32=[[REPLY_LIST], [instance]], strs=[[ED.instance_list_json(instance, ctx.state("dgn_cleared"))]])

    @router.route(S_DUNGEON, M.up["ENTER_DUNGEON"])
    def enter(ctx, rpc):
        args = _ints(rpc) + [0, 0]
        now = ctx.clock.now()
        work = ctx.work(DG.KEYS, read=DG.READ)
        data = DG.floors()
        try:
            run = DG.start(ctx.design, data, work, EN.Rules(ctx.design), args[0], args[1], business_day(now), now.timestamp(), rng)
        except DG.Refused as e:
            log.info("进本被拒：%s", e)
            return _error(ctx, e.code)
        ctx.put_work(work)
        ctx.legacy["dungeon_mirror"](run)
        log.info("进本：副本 %s / %s，楼层 %s", run["instance"], run["section"], run["floors"])
        ctx.send(C_DUNGEON, s32=[[REPLY_ENTER], [run["instance"], 0, 0]],
                 strs=[[DG.floor_json(data, run), DG.team_json(ctx.design, run, ctx.legacy["team_roles"]())]])

    @router.route(S_DUNGEON, M.up["GAME_START"])
    def game_start(ctx, rpc):
        ctx.send(C_DUNGEON, s32=[[REPLY_GAME_START], []], strs=[[]])

    @router.route(S_DUNGEON, M.up["BEGIN_TRIGGER"])
    def begin_trigger(ctx, rpc):
        work = ctx.work(DG.KEYS, read=DG.READ)
        try:
            updates = DG.pay(work, EN.Rules(ctx.design), ctx.clock.now().timestamp())
        except DG.Refused as e:
            log.info("楼层建好时扣 AP 失败：%s", e)
            return _error(ctx, e.code)
        ctx.put_work(work)
        if updates:
            log.info("楼层建好：扣进本 AP %s", work[DG.RUN]["ap"])
        for update in updates:
            ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])

    @router.route(S_DUNGEON, M.up["INTERACT"])
    def interact(ctx, rpc):
        args = _ints(rpc) + [0, 0]
        uid, kind = args[0], args[1]
        data, run = DG.floors(), ctx.state(DG.RUN)
        how = DG.interaction(data, run, uid, kind)
        if how == "battle":
            sid = DG.find(data, run, uid, kind)[2]
            spec = DB.spec(ctx.design, sid, uid, DB.rules(), data.get("groups") or {}, DG.BATTLE_SCENE)
            if spec and ctx.legacy["dungeon_battle"](uid, spec):
                log.info("地城开战：%s，敌人组 %s → %s（Lv%s）", uid, sid, spec["roles"], spec["lv"])
                return ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, kind, True)], strs=[[]])
            log.info("地城开不了战：%s（敌人组 %s 配不出敌人，或者正在战斗）", uid, sid)
            how = "ignore"
        if how == "next":
            work = ctx.work((DG.RUN,))
            run = DG.next_floor(work)
            ctx.put_work(work)
            ctx.legacy["dungeon_mirror"](run)
            log.info("下一层：%s", run["floors"][run["floor"]])
            ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, kind, True)], strs=[[]])
            return ctx.send(C_DUNGEON, s32=[[REPLY_NEXT], [1, run["instance"]]], strs=[[DG.floor_json(data, run)]])
        if how == "open":
            return ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, kind, True)], strs=[[]])
        log.info("交互没处理：uid %s Kind %s", uid, kind)
        _error(ctx, DG.ERR_INTERACT, [str(uid)])

    @router.route(S_DUNGEON, M.up["RETREAT"])
    def retreat(ctx, rpc):
        ints, strs = DG.retreat_reply(ctx.design, ctx.state(DG.RUN))
        log.info("撤退：section %s", ints[1])
        ctx.send(C_DUNGEON, s32=[[REPLY_REWARD], ints], strs=[strs])

    @router.route(S_DUNGEON, M.up["EXIT_DUNGEON"])
    def exit_dungeon(ctx, rpc):
        log.info("离开地城")
        ctx.put(DG.RUN, None)
        ctx.legacy["dungeon_mirror"](None)
        ctx.send(C_DUNGEON, s32=[[REPLY_EXIT], []], strs=[[]])
