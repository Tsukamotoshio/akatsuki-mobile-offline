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
from ..ids import C_BACKPACK, C_DUNGEON, C_ENERGY, S_DUNGEON
from ..proto import MODULES
from ..services import dungeon as DG
from ..services import bag as B
from ..services import currency as CUR
from ..services import dungeon_battle as DB
from ..services import dungeon_loot as DL
from ..services.rewards import Rewards
from ..services import energy as EN
from ..services import event_dungeon as ED

M = MODULES["dungeon"]
SAVE_KEYS = (DG.RUN, DL.WATER)
REPLY_ENTER, REPLY_NEXT, REPLY_INTERACT, REPLY_REWARD, REPLY_EXIT, REPLY_LIST, REPLY_GAME_START, REPLY_BREAK_BOX, REPLY_SALVAGE, REPLY_ERROR =     256, 257, 258, 259, 261, 262, 276, 278, 515, 2457
SHOW_SEPITH, SHOW_NONE, SHOW_BC = 2, 4, 5                                # 破坏箱的显示类型（BreakBoxType）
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
        run = DG.set_dynamic(work, DL.anchor_chests(ctx.design, DL.rules(), data, run, rng))
        ctx.put_work(work)
        ctx.legacy["dungeon_mirror"](run)
        log.info("进本：副本 %s / %s，楼层 %s，锚点宝箱 %s", run["instance"], run["section"], run["floors"], [it[2] for it in run["dynamic"]])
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
            run = DG.set_dynamic(work, DL.anchor_chests(ctx.design, DL.rules(), data, run, rng))
            ctx.put_work(work)
            ctx.legacy["dungeon_mirror"](run)
            log.info("下一层：%s", run["floors"][run["floor"]])
            ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, kind, True)], strs=[[]])
            return ctx.send(C_DUNGEON, s32=[[REPLY_NEXT], [1, run["instance"]]], strs=[[DG.floor_json(data, run)]])
        if how == "salvage":
            salvage = DG.find(data, run, uid, kind)[2]
            if open_chest(ctx, uid, salvage):
                return
            how = "ignore"                                           # 要钥匙但钥匙不够
        if how == "break":
            return break_box(ctx, uid)
        if how == "broken":
            group = DL.rules()["break_box"]["by_difficulty"][0]
            return ctx.send(C_DUNGEON, s32=[[REPLY_BREAK_BOX], [uid, DG.BREAK_BOX, 1, 1]], strs=[["1", str(SHOW_NONE), str(group)]])
        if how == "open":
            return ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, kind, True)], strs=[[]])
        log.info("交互没处理：uid %s Kind %s", uid, kind)
        _error(ctx, DG.ERR_INTERACT, [str(uid)])

    def loot_work(ctx):
        work = ctx.work(DG.LOOT_KEYS, read=DG.LOOT_READ)
        run = work[DG.RUN]
        difficulty = (ctx.design.row("dgn_section_info", run["section"]) or {}).get("_difficulty") or 1
        return work, run, difficulty, Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop"))

    def break_box(ctx, uid):
        """打碎破坏箱：278（播碎掉和飘字），然后货币变化。BC 水位中了显示 BC，否则显示七曜石。"""
        work, run, difficulty, rewards = loot_work(ctx)
        configured = DL.rules()
        got, shown = DL.break_box(configured, rewards, difficulty)
        bc = DL.bc_roll(work, rng)
        if bc:
            got["currency"][CUR.BC] = got["currency"].get(CUR.BC, 0) + bc
        equipped = B.equipped_slots(work.get("orbments"))
        result = DL.give(ctx.design, work, got, equipped)
        DG.mark_opened(work, uid)
        bag_rpcs = B.change_rpcs(work, result["changes"], equipped) if result["changes"] else None
        ctx.put_work(work)
        show = (SHOW_BC, configured["bc_giftbox"]) if CUR.BC in result["given"]["currency"] else (SHOW_SEPITH, shown)
        log.info("打碎破坏箱：%s → 货币 %s", uid, result["given"]["currency"])
        ctx.send(C_DUNGEON, s32=[[REPLY_BREAK_BOX], [uid, DG.BREAK_BOX, 1, 1]], strs=[["1", str(show[0]), str(show[1])]])
        if bag_rpcs:
            u32, u64, strs = bag_rpcs
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    def open_chest(ctx, uid, salvage):
        """开宝箱：先扣钥匙（要的话），再 515（客户端按 uid 记下结果，开箱动画播完显示）、258 status 1（播开箱动画），然后背包、货币变化。
        钥匙不够、或要钥匙的宝箱リュック放不下，返回 False，什么都没动。"""
        work, run, difficulty, rewards = loot_work(ctx)
        floor = run["floors"][run["floor"]]
        salvage_row = ctx.design.row("salvage_group", salvage) or {}
        equipped = B.equipped_slots(work.get("orbments"))
        needed = DL.keys(ctx.design, salvage_row)
        ok, key_changes = DL.take_keys(work, needed, equipped)
        if not ok:
            log.info("开宝箱 %s：钥匙不够（要 %s）", uid, needed)
            return False
        got = DL.chest(DL.rules(), rewards, floor, uid, salvage, salvage_row, difficulty)
        bc = DL.bc_roll(work, rng)
        if bc:
            got["currency"][CUR.BC] = got["currency"].get(CUR.BC, 0) + bc
        result = DL.give(ctx.design, work, got, equipped)
        if needed and len(result["given"]["items"]) < len([n for n in got["items"].values() if n > 0]):
            log.info("开宝箱 %s：リュック放不下，不开、不扣钥匙", uid)   # 钥匙是消耗品：放不下就整个不做（work 不提交）
            return False
        DG.mark_opened(work, uid)
        changes = key_changes + result["changes"]
        bag_rpcs = B.change_rpcs(work, changes, equipped) if changes else None
        ctx.put_work(work)
        log.info("开宝箱：%s（salvage %s）→ 货币 %s、物品 %s；没放下的 %s", uid, salvage, result["given"]["currency"], result["given"]["items"],
                 {k: v for k, v in got["items"].items() if k not in result["given"]["items"]})
        ctx.send(C_DUNGEON, s32=[[REPLY_SALVAGE], [uid]], strs=[[str(salvage), DL.result_json(result["given"]), ""]])
        ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, DG.SALVAGE, True)], strs=[[]])
        if bag_rpcs:
            u32, u64, strs = bag_rpcs
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        return True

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
