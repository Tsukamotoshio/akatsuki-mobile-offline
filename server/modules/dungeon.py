"""地城（活动副本）。已接管：GET_LIST 6（6a）、进本 ENTER_DUNGEON 0、楼层建好 BEGIN_TRIGGER 22、重连的 GAME_START 18、撤退 RETREAT 7、
离开 EXIT_DUNGEON 5（6b）、交互 INTERACT 2（敌人开战、门、出口去下一层，6c）。
宝箱、破坏箱（6d），最后一层的出口 = 通关结算（6e，services/dungeon_result）。断线重连 RECONNECT 20（6h）。规则和应答格式见 services/dungeon。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6b – 6e、6h。命令号在 sint32 桶。
命令号：proto.MODULES["dungeon"]（从客户端枚举生成）；下行命令号是客户端的常量类 DungeonRpcReplyCmd，用到哪个写哪个。
GET_LIST [实例] → REPLY_LIST 262 [实例] + strs[0] = InstanceListData 列表的 JSON（反汇编手游 ReplyInstanceListHandler：
intargs[0] 是实例、strargs[0] 交给 InstanceListHolder.AccessList，和 PC 同）。副本 → 难度的对应见 services/event_dungeon.SECTIONS。
"""
import json
import logging
import random

from ..core.clock import business_day
from ..ids import C_BACKPACK, C_DUNGEON, C_ENERGY, C_GENERAL, S_DUNGEON
from ..proto import MODULES
from ..services import battle_flow as BF
from ..services import battle_resume as BR
from ..services import dungeon as DG
from ..services import achievement_count as AN
from ..services import bag as B
from ..services import currency as CUR
from ..services import dungeon_battle as DB
from ..services import dungeon_heal as DH
from ..services import dungeon_loot as DL
from ..services import dungeon_result as DR
from ..services import battle_reward as RW
from ..services.gifts import give
from ..services.rewards import Rewards
from ..services import energy as EN
from ..services import level as LV
from ..services import event_dungeon as ED
from ..services import resume as RS
from ..services import team as TM
from ..services.battle import start as BS
from ..services.craft import craft_data
from ..services.strength import roles

M = MODULES["dungeon"]
SAVE_KEYS = (DG.RUN, DL.WATER, *DR.KEYS)
REPLY_NEXT, REPLY_INTERACT, REPLY_REWARD, REPLY_EXIT, REPLY_LIST, REPLY_GAME_START, REPLY_BREAK_BOX, REPLY_CHECK_SKILL, REPLY_SALVAGE, REPLY_ERROR = 257, 258, 259, 261, 262, 276, 278, 289, 515, 2457
REPLY_USE_SKILL, REPLY_REORDER, REMOVE_INTERACT = 272, 532, 514
DONE, KO = "dungeon_mob_done", "dungeon_ko"                               # 会话里：打死的怪 {楼层: [uid]}、有没有人倒下过（评价看）
CHEST_KEY = 112                                                          # 古ぼけた鍵：离开探索地时收回（物品说明）
CHANGE_CHECKPOINT, EXPLORATION = 532, 16                                 # 通用模块的改检查点，回探索场景
SHOW_SEPITH, SHOW_NONE, SHOW_BC = 2, 4, 5                                # 破坏箱的显示类型（BreakBoxType）
log = logging.getLogger(__name__)
_rng = random.Random()


def _ints(rpc):
    return [int(x) for x in rpc.s32[1]] if len(rpc.s32) > 1 else []


def _error(ctx, code, strs=()):
    ctx.send(C_DUNGEON, s32=[[REPLY_ERROR], [code]], strs=[list(strs)])


def fighters(ctx, run):
    """这一局的 [[先发], [替补]]，每人是战斗用的 RoleData。"""
    return [roles(ctx.design, ctx.session, row) for row in DG.members(ctx.session, run)]


def forget(ctx):
    """上一局留下的：打死的怪、有没有人倒下过、队伍的血量、没用完的古ぼけた鍵。"""
    for key in (DONE, KO, BF.CONDITION):
        ctx.put(key, None)
    work = ctx.work((*B.STORE, "backpack_buys", "ship_bonus", "orbments"))
    _, changes = B.take(work, CHEST_KEY, B.count(work, CHEST_KEY))
    if changes:
        ctx.put_work(work)
        u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)


def leave(ctx):
    forget(ctx)
    ctx.put(DG.RUN, None)


def remove_mob(ctx, uid):
    """地图上的怪不会自己消失，也不能再打。"""
    ctx.send(C_DUNGEON, s32=[[REMOVE_INTERACT], []], strs=[["[[%s,%d,1,0]]" % (uid, DG.MOB)]])


def open_sealed(ctx):
    """敌人清完、已经记成开了的封门，在客户端上打开。"""
    run = ctx.state(DG.RUN)
    for uid in DG.sealed(DG.floors(), run) if run else ():
        if DG.opened_key(run, uid) in (run.get("opened") or ()):
            ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, DG.GATE, True)], strs=[[]])


def open_battle(ctx, uid, spec, run):
    """碰到敌人。不开、返回 False 的：开场出错；正在打；这只怪这一层已经打死了（客户端抹掉它之前偶尔再发一次交互），补推一次抹掉。"""
    if ctx.state(BF.IN):
        return False
    if str(uid) in (ctx.state(DONE) or {}).get(run["floors"][run["floor"]], ()):
        remove_mob(ctx, uid)
        return False
    return BF.begin(ctx, {**spec, "mob": uid})


def battle_over(ctx, booked, battle, how, reward):
    run = ctx.state(DG.RUN)
    if RS.in_dungeon(run) and battle.get("ko"):
        ctx.put(KO, 1)
    if booked["source"] == "dungeon" and how == BF.WON:
        done, floor = ctx.state(DONE) or {}, run["floors"][run["floor"]]                  # 按楼层分开：uid 只在一层里不重复
        done = {**done, floor: [*done.get(floor, ()), str(booked["mob"])]}
        ctx.put(DONE, done)
        if DG.swept(DG.floors(), run, done[floor]):
            work = ctx.work((DG.RUN,))
            for uid in DG.sealed(DG.floors(), run):
                DG.mark_opened(work, uid)
            ctx.put_work(work)
        ctx.attempt("地城战斗的掉落", drop, ctx, booked, reward)                             # 出错也不连累打倒记录和封门


def drop(ctx, booked, reward):
    rewards, got = Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop")), {"currency": {}, "items": DB.drops(booked, DB.rules(), _rng)}
    for gift in DB.gifts(booked, DG.floors().get("groups") or {}):
        DR.add(got, rewards.resolve(gift, force=DL.FORCE["giftbox"]) or {})
    got = {kind: {int(k): v for k, v in got[kind].items() if v} for kind in ("currency", "items")}
    if not any(got.values()):
        return
    give(ctx, got, in_dungeon=True)
    work = ctx.work((DG.RUN,))
    DG.add_loot(work, got)
    ctx.put_work(work)
    RW.show(reward, got)                                        # 放最后：前面出错的话什么都没给


def battle_closed(ctx, booked, result):
    if booked["source"] == "dungeon" and result["how"] == BF.WON:
        ctx.after(BF.BACK, lambda later: (remove_mob(later, booked["mob"]), open_sealed(later)))


def subscribe(events):
    events.on("battle_over", battle_over)
    events.on("battle_closed", battle_closed)


def register(router, rng=None):
    rng = rng or _rng

    @router.route(S_DUNGEON, M.up["GET_LIST"])
    def get_list(ctx, rpc):
        args = _ints(rpc)
        instance = args[0] if args else 0
        ctx.send(C_DUNGEON, s32=[[REPLY_LIST], [instance]], strs=[[ED.instance_list_json(instance, ctx.state(DR.CLEARED), ctx.state(DR.RANKS))]])

    @router.route(S_DUNGEON, M.up["ENTER_DUNGEON"])
    def enter(ctx, rpc):
        args = _ints(rpc) + [0, 0]
        now = ctx.clock.now()
        work = ctx.work(DG.KEYS, read=DG.READ)
        data = DG.floors()
        try:
            counts = DR.today_counts(ctx.state(DR.PASSES), business_day(now).isoformat())
            run = DG.start(ctx.design, data, work, EN.Rules(ctx.design), args[0], args[1], business_day(now), now.timestamp(), rng, counts)
        except DG.Refused as e:
            log.info("进本被拒：%s", e)
            return _error(ctx, e.code)
        run = DG.set_dynamic(work, DL.anchor_chests(ctx.design, DL.rules(), data, run, rng))
        ctx.put_work(work)
        forget(ctx)
        log.info("进本：副本 %s / %s，楼层 %s，锚点宝箱 %s", run["instance"], run["section"], run["floors"], [it[2] for it in run["dynamic"]])
        ctx.send(C_DUNGEON, s32=[[DG.REPLY_ENTER], [run["instance"], 0, 0]],
                 strs=[[DG.floor_json(data, run), DG.team_json(ctx.design, run, fighters(ctx, run))]])
        items = DL.start_items(DL.rules(), run["section"])
        if items:
            give(ctx, {"items": items}, in_dungeon=True)

    @router.route(S_DUNGEON, M.up["RECONNECT"])
    def reconnect(ctx, rpc):
        """登录后选了继续（0）或放弃（1）。继续：重连进本 256，楼层还原好客户端发 GAME_START。放弃：这一局不算，改检查点让客户端去街区。"""
        run = ctx.state(DG.RUN)
        if not RS.in_dungeon(run) or _ints(rpc)[:1] == [1] or not DG.known(ctx.design, DG.floors(), run):
            log.info("地城重连：不续，回街区")
            BR.give_up(ctx)
            leave(ctx)
            return ctx.send(C_GENERAL, u32=[[CHANGE_CHECKPOINT], [EXPLORATION]], strs=[[]])        # 客户端固定要弹一个字符串数组
        battle = RS.load(ctx)
        log.info("地城重连：副本 %s / %s，第 %s 层%s", run["instance"], run["section"], run["floor"] + 1, "，战斗中" if battle else "")
        done = (ctx.state(DONE) or {}).get(run["floors"][run["floor"]]) or ()
        team = DG.team_rows(ctx.design, run, fighters(ctx, run))
        ctx.send(C_DUNGEON, s32=[[DG.REPLY_ENTER], [run["instance"], 1, 0]],
                 strs=[DG.reconnect_strings(DG.floors(), run, team, BR.condition(ctx), done)])

    @router.route(S_DUNGEON, M.up["GAME_START"])
    def game_start(ctx, rpc):
        """只有重连时客户端才发（楼层还原好了）：掉线时在战斗里的，接着把那一场推过去。"""
        ctx.send(C_DUNGEON, s32=[[REPLY_GAME_START], []], strs=[[]])
        ctx.emit("dungeon_resumed")
        if ctx.state(BF.IN):
            BR.go_on(ctx)

    @router.route(S_DUNGEON, M.up["TEAM_ORDER_MODIFY"])
    def reorder(ctx, rpc):
        """地城里改编成，只管这一局。客户端按应答里的下标换人，不回会一直转圈，所以对不上的回原来的顺序。"""
        order, work, main = _ints(rpc), ctx.work((DG.RUN,)), TM.main_uids(ctx.session)
        if work.get(DG.RUN) and DG.reorder(work, main, order):
            ctx.put_work(work)
            log.info("地城里改编成：%s", work[DG.RUN]["team"])
        else:
            log.warning("地城里改编成对不上：%s", order)
            order = list(range(sum(map(len, DG.team_uids(work.get(DG.RUN), main)))))
        ctx.send(C_DUNGEON, s32=[[REPLY_REORDER], order], strs=[[]])

    @router.route(S_DUNGEON, M.up["USE_SKILL"])
    def use_skill(ctx, rpc):
        """放回复アーツ（services/dungeon_heal）。放不出来的回空列表，菜单才会解锁。"""
        run, out = ctx.session.get(DG.RUN), []
        if RS.in_dungeon(run) and not ctx.session.get("in_battle"):
            sid, ((caster, *_), targets) = _ints(rpc)[0], json.loads(rpc.strs[0][0])
            out, now = DH.cast(ctx.design, ctx.session, DG.members(ctx.session, run), craft_data(ctx.design, ctx.session), BR.condition(ctx), sid, caster, targets)
            if out:
                ctx.put(BS.CONDITION, now)
            log.info("地城里放回复アーツ %s：%s", sid, out or "放不出来")
        ctx.send(C_DUNGEON, s32=[[REPLY_USE_SKILL], []], strs=[[json.dumps(out, separators=(",", ":"))]])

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
        act(ctx, uid, kind, data, run, how)
        now = ctx.state(DG.RUN)
        if how != "ignore" and len(args) >= 6 and now["floor"] == run["floor"]:       # [uid, Kind, x, y, …]，x、y 是队长站的格子，重连时站回去
            ctx.put(DG.RUN, dict(now, at=args[2:4]))

    def act(ctx, uid, kind, data, run, how):
        if how == "battle":
            sid = DG.find(data, run, uid, kind)[2]
            spec = DB.spec(ctx.design, sid, uid, DB.rules(), data.get("groups") or {}, DG.BATTLE_SCENE)
            if spec and open_battle(ctx, uid, dict(spec, source="dungeon", cp=ctx.design.row("dgn_section_info", run["section"])["_defalutCP"]), run):
                log.info("地城开战：%s，敌人组 %s → %s（Lv%s）", uid, sid, spec["roles"], spec["lv"])
                return ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, kind, True)], strs=[[]])
            log.info("地城开不了战：%s（敌人组 %s 配不出敌人，或者正在战斗）", uid, sid)
            how = "ignore"
        if how == "next":
            work = ctx.work((DG.RUN,))
            run = DG.next_floor(work)
            run = DG.set_dynamic(work, DL.anchor_chests(ctx.design, DL.rules(), data, run, rng))
            ctx.put_work(work)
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
        if how == "clear":
            return clear(ctx, uid, kind, data)
        if how == "broken":
            group = DL.rules()["break_box"]["by_difficulty"][0]
            return ctx.send(C_DUNGEON, s32=[[REPLY_BREAK_BOX], [uid, DG.BREAK_BOX, 1, 1]], strs=[["1", str(SHOW_NONE), str(group)]])
        if how == "open":
            work = ctx.work((DG.RUN,))
            DG.mark_opened(work, uid)
            ctx.put_work(work)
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
        box = str(DG.find(DG.floors(), run, uid, DG.BREAK_BOX)[2])
        got, shown = DL.break_box(configured, rewards, difficulty, (DG.floors().get("boxes") or {}).get(box))
        bc = DL.bc_roll(work, rng)
        if bc:
            got["currency"][CUR.BC] = got["currency"].get(CUR.BC, 0) + bc
        equipped = B.equipped_slots(work.get("orbments"))
        result = DL.give(ctx.design, work, got, equipped)
        ctx.emit("count", what={"box": 1})
        DG.mark_opened(work, uid)
        DG.add_loot(work, result["given"])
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
        """开宝箱：先扣钥匙（要的话），再 515（客户端按 uid 记下结果，开箱动画播完显示）、258 isLock 1 + status 1（播开箱动画、停在打开的样子），然后背包、货币变化。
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
        got = DL.chest(DL.rules(), rewards, floor, uid, salvage, salvage_row, difficulty, rng)
        bc = DL.bc_roll(work, rng)
        if bc:
            got["currency"][CUR.BC] = got["currency"].get(CUR.BC, 0) + bc
        result = DL.give(ctx.design, work, got, equipped)
        if needed and len(result["given"]["items"]) < len([n for n in got["items"].values() if n > 0]):
            log.info("开宝箱 %s：リュック放不下，不开、不扣钥匙", uid)   # 钥匙是消耗品：放不下就整个不做（work 不提交）
            return False
        ctx.emit("count", what={"gold_chest": int(DL.tier(DL.rules(), salvage_row) in DL.GOLD)})
        DG.mark_opened(work, uid)
        DG.add_loot(work, result["given"])
        changes = key_changes + result["changes"]
        bag_rpcs = B.change_rpcs(work, changes, equipped) if changes else None
        ctx.put_work(work)
        log.info("开宝箱：%s（salvage %s）→ 货币 %s、物品 %s；没放下的 %s", uid, salvage, result["given"]["currency"], result["given"]["items"],
                 {k: v for k, v in got["items"].items() if k not in result["given"]["items"]})
        ctx.send(C_DUNGEON, s32=[[REPLY_SALVAGE], [uid]], strs=[[str(salvage), DL.result_json(result["given"]), ""]])
        ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, DG.SALVAGE, True, lock=True)], strs=[[]])
        if bag_rpcs:
            u32, u64, strs = bag_rpcs
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        return True

    def looted(ctx, run):
        """这一局到手的。"""
        got = run.get("loot") or {}
        return DR.add({}, {"currency": got.get("currency"), "items": got.get("items")})

    def clear(ctx, uid, kind, data):
        """通关：评价、记录（通关过、最好评价、今天的次数）、首次 S 的奖励和翻牌礼盒入账，然后 258（出口的动画）、货币变化、
        259 Success、新的选关列表、分队经验、戦闘手帳。规则见 services/dungeon_result。"""
        day = business_day(ctx.clock.now()).isoformat()
        work = ctx.work((DG.RUN, *DR.KEYS, "currencies"))
        run = work[DG.RUN]
        section = run["section"]
        section_row = ctx.design.row("dgn_section_info", section) or {}
        configured = DR.rules()
        counts = DR.tally(data, run, ctx.state(DONE))
        ko = bool(ctx.state(KO))
        letter = DR.rank(configured, counts, ko)
        first_s = DR.record(work, section, letter, day)
        rewards = Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop"))
        gift_ids = DR.gift_ids(ctx.design.row("dgn_result", section_row.get("_resultId") or 0))
        gift = DR.add({}, *[rewards.resolve(g, force=1) or {} for g in gift_ids])
        bonus = (configured["first_s"].get("currency") or {}) if first_s else {}
        gained = DR.clear_items(configured, section, rng)
        updates = []

        def grant(amounts):
            """货币入账，返回实际加上的 {种类字符串: 数}（到持有上限的只算加上的）。"""
            nonlocal updates
            out = {}
            for t, n in sorted(amounts.items(), key=lambda kv: int(kv[0])):
                before = CUR.get(work, int(t))
                updates += CUR.grant(work, int(t), int(n))[1]
                if CUR.get(work, int(t)) > before:
                    out[str(t)] = CUR.get(work, int(t)) - before
            return out
        gift_given = grant(gift.get("currency") or {})
        given = DR.add(DR.add({}, {"currency": gift_given}), {"currency": grant(bonus)})["currency"]
        work[DG.RUN] = dict(run, cleared=True)
        ctx.put_work(work)
        loot = DR.add(looted(ctx, run), {"currency": given, "items": gained})
        exp = int(section_row.get("_expValue") or 0)
        bc = int(loot["currency"].get(str(CUR.BC), 0))
        ints, strs = DR.reply(section_row, section, letter, DR.result_data(counts, ko, loot), exp, bc,
                              DR.gift_json({"currency": gift_given}) if gift_ids else "")
        log.info("通关：section %s 评价 %s（敌人 %s、宝箱 %s、战斗不能 %s）首次 S %s，翻牌 %s，货币 %s，物品 %s，分队经验 %s", section, letter,
                 counts["mobs"], counts["chests"], ko, first_s, gift_ids, given, gained, exp)
        ctx.send(C_DUNGEON, s32=[[REPLY_INTERACT], DG.interact_reply(uid, kind, True)], strs=[[]])
        for update in updates:
            index, u32, s32, ustrs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=ustrs)
        if gained:
            give(ctx, {"items": gained})
        ctx.send(C_DUNGEON, s32=[[REPLY_REWARD], ints], strs=[strs])
        # 选关列表客户端有缓存就不再请求（InstanceListHolder.HasList），通关过、最好评价要主动推一次新的，覆盖缓存
        ctx.send(C_DUNGEON, s32=[[REPLY_LIST], [run["instance"]]],
                 strs=[[ED.instance_list_json(run["instance"], work[DR.CLEARED], work[DR.RANKS])]])
        ctx.emit("count", what={"event_explore" if run["instance"] >= ED.TRAINING else "explore": 1, "s_rank": int(letter == "S"),
                                "material": AN.materials(ctx.design, loot["items"])})
        LV.push(ctx, exp)
        ctx.emit("combat", what={"dungeon": 1})

    @router.route(S_DUNGEON, M.up["RETREAT"])
    def retreat(ctx, rpc):
        ints, strs = DG.retreat_reply(ctx.design, ctx.state(DG.RUN))
        log.info("撤退：section %s", ints[1])
        ctx.send(C_DUNGEON, s32=[[REPLY_REWARD], ints], strs=[strs])

    @router.route(S_DUNGEON, M.up["CHECK_SKILL_ID"])
    def explore_buffs(ctx, rpc):
        """命令 → 状態：探索增益一览（strs[0] = {捞取 id: 技能 id}）。增益卡没有启用，一直是空的；不回按钮就再也点不动。"""
        ctx.send(C_DUNGEON, s32=[[REPLY_CHECK_SKILL], []], strs=[[""]])

    @router.route(S_DUNGEON, M.up["EXIT_DUNGEON"])
    def exit_dungeon(ctx, rpc):
        log.info("离开地城")
        run = ctx.state(DG.RUN)
        if run and not run.get("cleared"):                          # 没通关，捡到的素材也算；通关了的在通关时数过
            ctx.emit("count", what={"material": AN.materials(ctx.design, looted(ctx, run)["items"])})
        leave(ctx)
        ctx.send(C_DUNGEON, s32=[[REPLY_EXIT], []], strs=[[]])
