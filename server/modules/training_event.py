"""训练活动：主线 / 素材探索地、活动关卡、大乱闘、战斗训练的关卡（表 training_event，4273 关）。规则和存档见 services/training_event。

上行 PlayerTrainingEventServerCmd(uint cmd, ulong id, List<uint>)：1 Sync、2 Execute [关卡]、3 Purchase [购买组]、4 Rush [关卡, 次数]（手游版的 Execute 只带关卡号，PC 版多一个）。
下行 17 Sync、18 Execute、19 Purchase、20 Rush、21 BattleEnd、22 Activate、23 Inactivate；第一个整数是错误码（0 成功）。

Purchase 3 没做：客户端只在 _extraResetType 为 1 的关里才会发（PanelQuickBattle.CheckStageReset），现有数据 4273 关全是 0，_bcPurchaseGroup 这一列客户端一次都没读过，所以不会收到。
Execute：按客户端的规则校验（services/training_event.startable），再扣 AP / 入场道具、记进入次数，应答 18 [0, 关卡, 今天的进入次数, 通关标记]
（反汇编 HandleExecuteReplyCmd：第三个整数直接写进客户端的 entrance，第四个不为 0 就把这一关记进 reward；只回两个的话客户端读第三个时越界报「event execution error」）。失败应答 18 [18]。
  战斗关（_type 1）：先接任务（客户端要先认识它，之后的完成才不会被丢），应答的通关标记给 0，再开战；打赢的奖励在 battle_over。
  没有任务的宝箱关（_type 2，540 关里 516 关）不战斗，Execute 就开：给 _rushGift（第一次再给 _clearGift），通关标记给 1；
  没有任务的剧情关（_type 0，140 个活动剧情）也一样：客户端收到应答自己放剧情（PanelQuickBattle.Executed 读 _action 当剧情号），放完按通关标记弹首通奖励，服务器不推剧情；
  有任务的剧情关（教学，30 关）推放剧情的触发器，它顺带完成任务；有任务的宝箱关（24 关）没有剧情，直接完成任务。
Rush [关卡, 回数]：扫荡，规则和应答见 services/training_event.rush；应答 20 [错误码, 关卡, 总分队经验, 现在的进入次数, 购买次数]，strs[0] 是 GiftBoxResultInfo 的 JSON
{"currency": {...}, "item": {...}, "role": {...}}（反汇编 HandleRushReplyCmd：整数读到下标 4，写进 entrance 和 purchase；三个键都要有，缺了客户端报告界面空引用）。
打赢战斗关：评价星、_rushGift、分队经验马上给（结算画面列得出来），没有任务的关第一次再给 _clearGift；关卡的任务等面板重开（Sync / Rush / Execute）才完成。
"""
import json
import logging

from ..core.errors import GameError
from ..ids import C_BACKPACK, C_ENERGY, C_TRAINING_EVENT, S_TRAINING_EVENT
from ..net.rpc import Rpc
from ..proto import MODULES
from ..services import achievement_count as AN
from ..services import bag as B
from ..services import battle_flow as BF
from ..services import battle_reward as BR
from ..services import currency as CUR
from ..services import energy as EN
from ..services import level as LV
from ..services import story as ST
from ..services import training_event as TE
from ..services.gifts import give, merged
from ..services.rewards import Rewards

M = MODULES["training_event"]
AVG_STAGE, BATTLE_STAGE, REWARD_STAGE = 0, 1, 2                           # TrainingEventStageType：剧情、战斗、宝箱
SAVE_KEYS = TE.SAVE_KEYS
SENT_KEY = "_te_hidden"                                                   # 只在会话里（不落盘）：这个会话告诉过客户端的 hidden 关卡号
log = logging.getLogger(__name__)


def subscribe(events):
    events.on("new_day", new_day)
    events.on("battle_over", battle_over)


def _open(ctx, *gifts):
    rewards = Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop"))
    return merged(*(rewards.resolve(gid, force=1) for gid in gifts if gid))


def battle_over(ctx, booked, battle, how, reward):
    if booked["source"] != "training" or how != BF.WON:
        return
    te, row = booked["te"], TE.stage(ctx.design, booked["te"])
    work = ctx.work(TE.SAVE_KEYS, read=TE.READ)
    done = TE.cleared(ctx.design, work, te)
    got = _open(ctx, row["_rushGift"], 0 if done or row["_quest"] else row["_clearGift"])
    TE.mark_cleared(work, te)
    if row["_quest"] and not done:
        work[TE.PENDING] = {"quest": row["_quest"]}
    ctx.put_work(work)
    give(ctx, got)
    LV.push(ctx, row["_rewardExp"], hold=True)
    AN.achieve(ctx, [a for a in row["_stageAchv"] if a])
    ctx.emit("count", what=AN.stage_cleared(ctx.design, row, got["items"]))
    BR.show(reward, got)                                               # 放最后：前面出错的话什么都没给
    log.info("训练关 %s 打赢：%s、分队经验 %s", te, got, row["_rewardExp"])


def finish_last(ctx):
    """面板重开：上一场打赢的关，任务现在完成。"""
    pending = ctx.state(TE.PENDING)
    if not pending:
        return
    ctx.put(TE.PENDING, None)
    if row := TE.stage(ctx.design, pending.get("te") or 0):                # 旧实现打赢后存下的
        got = _open(ctx, row["_rushGift"])
        give(ctx, got)
        ctx.emit("count", what={"material": AN.stage_materials(ctx.design, row, got["items"])})
    quest = ctx.design.row("quest", pending["quest"])
    if quest:
        ST.play(ctx, "server_trigger", quest["_stepTriggersOnCheck"][0])


def new_day(ctx, day, previous):
    """换日：进入次数复位。hidden 也可能变了（大乱闘换周、逐日放关、管理页改了的配置）：和这个会话上次告诉客户端的 hidden 比，多出来的推 Activate 22，没了的推 Inactivate 23。
    这个会话还没同步过（登录时 new_day 在 Sync 之前）就什么都不推，Sync 会发全量。"""
    if ctx.design is None:
        return
    work = ctx.work(("qb_entrance",), read=(TE.COMEBACK,))
    TE.new_day(ctx.design, work)
    ctx.put_work(work)
    sent = ctx.state(SENT_KEY)
    if sent is None:
        return
    now = ctx.clock.now().timestamp()
    want = TE.hidden_data(ctx.design, now, TE.back_since(work))
    for rid in sorted(set(want) - set(sent)):
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Activate"]], [0, rid, want[rid]]], u64=[[0]], strs=[[]])
    for rid in sorted(set(sent) - set(want)):
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Inactivate"]], [0, rid]], u64=[[0]], strs=[[]])
    ctx.put(SENT_KEY, sorted(want))


def register(router):
    @router.route(S_TRAINING_EVENT, M.up["Sync"])
    def sync(ctx, rpc):
        rid = rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0
        ctx.attempt("上一关的任务", finish_last, ctx)
        work = ctx.work(SAVE_KEYS, read=TE.READ)
        now = ctx.clock.now().timestamp()
        hidden = TE.hidden_data(ctx.design, now, TE.back_since(work))
        ctx.put(SENT_KEY, sorted(hidden))
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Sync"]], [0, TE.panel_seconds(now)]], u64=[[rid]],
                 strs=[[json.dumps(TE.sync_data(work, hidden), separators=(",", ":"))]])

    @router.route(S_TRAINING_EVENT, M.up["Rush"])
    def rush(ctx, rpc):
        rid = rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0
        te = int(rpc.u32[1][0]) if len(rpc.u32) > 1 and rpc.u32[1] else 0
        times = int(rpc.u32[1][1]) if len(rpc.u32) > 1 and len(rpc.u32[1]) > 1 else 1
        ctx.attempt("上一关的任务", finish_last, ctx)
        work = ctx.work(TE.KEYS, read=TE.READ)
        try:
            result = TE.rush(ctx.design, work, EN.Rules(ctx.design), Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop")),
                             te, times, ctx.clock.now().timestamp())
            changes = result["changes"]
            if changes:
                u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
        except TE.Refused as e:
            log.info("训练关 %s 扫荡 %s 回被拒：%s", te, times, e)
            return ctx.send(C_TRAINING_EVENT, u32=[[M.down["Rush"]], [M.errno["RushError"]]], u64=[[rid]], strs=[[]])
        ctx.put_work(work)
        if changes:
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        for update in result["ap_updates"]:
            ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])
        got = {"currency": {str(k): v for k, v in result["got"]["currency"].items() if v},
               "item": {str(k): v for k, v in result["got"]["items"].items() if v}, "role": {}}
        log.info("训练关 %s 扫荡 %s 回：货币 %s、物品 %s、分队经验 %s", te, times, result["got"]["currency"], result["got"]["items"], result["exp"])
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Rush"]], [0, te, result["exp"], result["entrance"], 0]], u64=[[rid]],
                 strs=[[json.dumps(got, separators=(",", ":"))]])

        row = TE.stage(ctx.design, te)
        ctx.emit("count", what={"rush": times, **AN.stage_cleared(ctx.design, row, result["got"]["items"], times)})
        LV.push(ctx, result["exp"])

    @router.route(S_TRAINING_EVENT, M.up["Execute"])
    def execute(ctx, rpc):
        rid = rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0
        te = int(rpc.u32[1][0]) if len(rpc.u32) > 1 and rpc.u32[1] else 0
        ctx.attempt("上一关的任务", finish_last, ctx)
        work = ctx.work(TE.KEYS, read=TE.READ)
        now, chest = ctx.clock.now().timestamp(), None
        try:
            if ctx.session.get(BF.IN):
                raise TE.Refused("正在战斗，忽略重复的出击")
            row = TE.startable(ctx.design, work, te, now)
            result = TE.enter(ctx.design, work, EN.Rules(ctx.design), row, te, now)
            if row["_type"] in (AVG_STAGE, REWARD_STAGE) and not row["_quest"]:
                chest = TE.open_chest(ctx.design, work, te, Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop")))
        except TE.Refused as e:
            log.info("训练关 %s 进不去：%s", te, e)
            return ctx.send(C_TRAINING_EVENT, u32=[[M.down["Execute"]], [M.errno["ExecuteError"]]], u64=[[rid]], strs=[[]])
        ctx.put_work(work)
        changes = result["changes"] + (chest["changes"] if chest else [])
        if changes:
            u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in (chest["updates"] if chest else []):
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        for update in result["ap_updates"]:
            ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])
        quest, done = row["_quest"], TE.cleared(ctx.design, work, te)
        if quest:
            ST.play(ctx, "force_accept", quest)
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Execute"]], [0, te, work["qb_entrance"][str(te)], 1 if chest else 0]], u64=[[rid]], strs=[[]])
        if chest:
            ctx.emit("count", what=AN.stage_cleared(ctx.design, row, chest["got"]["items"]))
        elif row["_type"] == BATTLE_STAGE:
            if not BF.begin(ctx, TE.battle_spec(ctx.design, row)):
                raise GameError("开不了战", Rpc.make(C_TRAINING_EVENT, u32=[[M.down["Execute"]], [M.errno["ExecuteError"]]], u64=[[rid]], strs=[[]]))
        elif lesson := TE.lesson(ctx.design, quest, done):
            ctx.attempt("教学剧情", ST.play, ctx, "server_trigger", lesson)
        elif not done:
            ctx.attempt("教学关的任务", ST.play, ctx, "force_finish", quest)
