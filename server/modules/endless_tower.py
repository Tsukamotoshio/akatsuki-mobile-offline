"""无限之塔。已接管：同步 Sync 2、编成 EditTeam 4（6g-1a），开战 / 自动攻略 StartStage 1（6g-1b-1），买钥匙 BuyKey 3、每月重置（6g-1b-2）。
打赢后的结算（每次通关的奖励、评价星、「無限の塔攻略」成就，第一次打过时的任务和初回奖励）在 battle_over；
开战时算一次日间成就的「無限の塔を挑戦」。
规则和协议见 services/endless_tower。命令号在 sint32 桶：上行 [[命令], [整数…]]，下行同样。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6g。
"""
import json
import logging

from ..core.clock import business_day
from ..core.errors import GameError
from ..ids import C_BACKPACK, C_ENDLESS_TOWER, C_ENERGY, C_QUEST, S_ENDLESS_TOWER
from ..net.rpc import Rpc
from ..proto import MODULES
from ..services import bag as B
from ..services import achievement_count as AN
from ..services import battle_flow as BF
from ..services import battle_reward as BR
from ..services import currency as CUR
from ..services import endless_tower as ET
from ..services import energy as EN
from ..services import level as LV
from ..services import quest as QS
from ..services import role_data as RD
from ..services import story as ST
from ..services import team as TM
from ..services.gifts import give, merged
from ..services.rewards import Rewards

M = MODULES["endless_tower"]
SAVE_KEYS = (ET.KEY,)
START_REPLY, SYNC_REPLY, BUY_KEY_REPLY, EDIT_TEAM_REPLY = 4097, 4098, 4099, 4100
RD_KEYS = ("roles_owned", "role_base_gone", "role_dupes", "role_uid_override")      # role_data.instances 读的键
log = logging.getLogger(__name__)


def subscribe(events):
    events.on("new_day", new_day)
    events.on("battle_over", battle_over)


def battle_over(ctx, booked, battle, how, reward):
    if booked["source"] != "tower" or how != BF.WON:
        return
    design, row = ctx.design, ET.by_trigger(ctx.design, booked["trigger_id"])
    rewards = Rewards(design.table("giftbox"), design.table("itemdrop"))
    got, exp, first = merged(ET.clear_gift(rewards, row)), ET.clear_exp(row), not ET.done(ctx.session, row["_quest"])
    give(ctx, got)
    LV.push(ctx, exp, hold=True)
    if first:
        def finish():
            ST.play(ctx, "force_accept", row["_quest"])
            ST.play(ctx, "force_finish", row["_quest"], False)          # 初回奖励是任务的报酬触发器里的礼盒，下面直接发
        ctx.attempt("塔层的任务", finish)
        gift = ET.first_clear_gift(design, row)
        give(ctx, (rewards.resolve(gift, force=1) if gift else None) or {})
    AN.achieve(ctx, ET.stars(row) + [a for a in [ET.clear_achievement(design, row)] if a])
    BR.show(reward, got)                                               # 放最后：前面出错的话什么都没给
    log.info("无限之塔第 %s 层打赢：%s、分队经验 %s%s", row["_id"], got, exp, "，第一次通关" if first else "")


def new_day(ctx, day, previous):
    """跨月：塔层的任务清掉（services/endless_tower.month_reset），客户端逐个收 517 Reset。登录时（同步之前）客户端还没有任务，收到会忽略。"""
    if ctx.design is None:
        return
    work = ctx.work(QS.SAVE_KEYS)
    gone = ET.month_reset(ctx.design, work, day, previous)
    if not gone:
        return
    ctx.put_work(work)
    for qid in gone:
        ctx.send(C_QUEST, u32=[[QS.RESET], [qid]], strs=[[]])
    log.info("无限之塔每月重置：清掉 %s 个层的任务", len(gone))


def _ints(rpc):
    return [int(x) for x in rpc.s32[1]] if len(rpc.s32) > 1 else []


def _default(ctx):
    return ET.default_team(TM.main_uids(ctx.session), TM.slots(ctx.session))


def _owned(ctx):
    return [uid for _, uid, _ in RD.instances(ctx.work(RD_KEYS))]


def _rid_of(ctx):
    return {uid: rid for _, uid, rid in RD.instances(ctx.work(RD_KEYS))}


def _start_reply(ctx, code, tower, wipe, strs=()):
    ctx.send(C_ENDLESS_TOWER, s32=[[START_REPLY], [code, tower, 1 if wipe else 0]], strs=[list(strs)])


def _wipe_out(ctx, tower, day, now):
    work = ctx.work(ET.WIPE_KEYS, read=ET.READ)
    try:
        result = ET.wipe_out(ctx.design, work, EN.Rules(ctx.design), Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop")), tower, day, now)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
    except ET.Refused as e:
        log.info("无限之塔第 %s 层自动攻略被拒：%s", tower, e)
        return _start_reply(ctx, e.code, tower, True)
    ctx.put_work(work)
    if result["changes"]:
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
    for update in result["updates"]:
        index, u32, s32, strs = CUR.update_rpc(update)
        ctx.send(index, u32=u32, s32=s32, strs=strs)
    for update in result["energy_updates"]:
        ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])
    log.info("无限之塔第 %s 层自动攻略：货币 %s、物品 %s", tower, result["got"]["currency"], result["got"]["items"])
    _start_reply(ctx, 0, tower, True, [ET.gift_json(result["got"])])


def register(router):
    @router.route(S_ENDLESS_TOWER, M.up["Sync"])
    def sync(ctx, rpc):
        strs = ET.sync_strings(ctx.design, business_day(ctx.clock.now()), ctx.state(ET.KEY), _default(ctx), _owned(ctx))
        ctx.send(C_ENDLESS_TOWER, s32=[[SYNC_REPLY], [0, 1]], strs=[strs])

    @router.route(S_ENDLESS_TOWER, M.up["StartStage"])
    def start_stage(ctx, rpc):
        args = _ints(rpc) + [0, 0]
        tower, wipe = args[0], args[1] == 1
        now = ctx.clock.now()
        if wipe:
            return _wipe_out(ctx, tower, business_day(now), now.timestamp())
        work = ctx.work(EN.KEYS, read=ET.READ)
        try:
            row, updates = ET.start(ctx.design, work, EN.Rules(ctx.design), tower, business_day(now), now.timestamp())
            spec = ET.battle_spec(ctx.design, row, ET.lineups())
            if not spec:
                raise ET.Refused(ET.INVALID_TOWER_ID, "层 %s 配不出敌人" % tower)
        except ET.Refused as e:
            log.info("无限之塔第 %s 层开不了战：%s", tower, e)
            return _start_reply(ctx, e.code, tower, False)
        team = ET.party(ctx.state(ET.KEY), row["_group"], _default(ctx), _owned(ctx), _rid_of(ctx))
        ctx.put_work(work)
        for update in updates:
            ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])
        ST.play(ctx, "force_accept", row["_quest"])                       # 客户端要先认识这一层的任务，打赢后的完成才不会被丢；已完成的不重接
        _start_reply(ctx, 0, tower, False)
        log.info("无限之塔第 %s 层开战：敌人 %s（Lv%s），队伍 %s", tower, spec["roles"], spec["lv"], team["starters"] + team["bench"])

        ctx.emit("count", what={"tower": int(ET.counts_daily(row))})
        if not BF.begin(ctx, spec, team):
            raise GameError("开不了战", Rpc.make(C_ENDLESS_TOWER, s32=[[START_REPLY], [ET.INVALID_TOWER_ID, tower, 0]], strs=[[]]))

    @router.route(S_ENDLESS_TOWER, M.up["BuyKey"])
    def buy_key(ctx, rpc):
        args = _ints(rpc) + [0, 0, 0]
        tower, wipe = args[0], 1 if args[2] == 1 else 0
        now = ctx.clock.now()
        work = ctx.work(ET.BUY_KEYS, read=ET.READ)
        try:
            result = ET.buy_key(ctx.design, work, EN.Rules(ctx.design), tower, business_day(now), now.timestamp())
        except ET.Refused as e:
            log.info("无限之塔第 %s 层买钥匙被拒：%s", tower, e)
            return ctx.send(C_ENDLESS_TOWER, s32=[[BUY_KEY_REPLY], [e.code, tower, wipe]], strs=[[]])
        if result["keys"]:                                                  # 钥匙已经够了：什么都不改
            ctx.put_work(work)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        for update in result["energy_updates"]:
            ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])
        log.info("无限之塔第 %s 层买钥匙：%s 把，%s BC", tower, result["keys"], result["price"])
        ctx.send(C_ENDLESS_TOWER, s32=[[BUY_KEY_REPLY], [0, tower, wipe]], strs=[[]])

    @router.route(S_ENDLESS_TOWER, M.up["EditTeamOrUpdateEnergy"])
    def edit_team(ctx, rpc):
        args = _ints(rpc)
        members = list(rpc.strs[0]) if rpc.strs and rpc.strs[0] else []
        group = args[0] if args else -1
        try:
            saved, members, deploy = ET.save_team(ctx.state(ET.KEY), ctx.design, group, members, args[1:], _default(ctx), _owned(ctx))
        except ValueError as e:
            log.info("无限之塔编成没存：%s", e)
            return ctx.send(C_ENDLESS_TOWER, s32=[[EDIT_TEAM_REPLY], [ET.INVALID_TOWER_ID]], strs=[[]])
        ctx.put(ET.KEY, saved)
        log.info("无限之塔编成：塔组 %s → %s %s", group, members, deploy)
        ctx.send(C_ENDLESS_TOWER, s32=[[EDIT_TEAM_REPLY], [0]],
                 strs=[[json.dumps(members, separators=(",", ":")), json.dumps(deploy, separators=(",", ":"))]])
