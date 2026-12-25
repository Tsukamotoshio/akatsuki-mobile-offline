"""训练活动：主线 / 素材探索地、活动关卡、大乱闘、战斗训练的关卡（表 training_event，4273 关）。规则和存档见 services/training_event。

上行 PlayerTrainingEventServerCmd(uint cmd, ulong id, List<uint>)：1 Sync、2 Execute [关卡]、3 Purchase [购买组]、4 Rush [关卡, 次数]（手游版的 Execute 只带关卡号，PC 版多一个）。
下行 17 Sync、18 Execute、19 Purchase、20 Rush、21 BattleEnd、22 Activate、23 Inactivate；第一个整数是错误码（0 成功）。

已接管：Sync 1（T1）、Execute 2（T2）、宝箱关的开箱和记通关（T3）、Rush 4（T4）。Purchase 3 没做：客户端只在 _extraResetType 为 1 的关里才会发（PanelQuickBattle.CheckStageReset），现有数据 4273 关全是 0，
_bcPurchaseGroup 这一列客户端一次都没读过，所以不会收到；旧实现回 PurchaseError，留着；战斗关胜利后的奖励、记通关、结算任务由桥包住旧代码做（legacy_bridge.install_training）。
Execute：按客户端的规则校验（services/training_event.startable），再扣 AP / 入场道具、记进入次数，应答 18 [0, 关卡, 今天的进入次数, 通关标记]
（反汇编 HandleExecuteReplyCmd：第三个整数直接写进客户端的 entrance，第四个不为 0 就把这一关记进 reward；旧实现只回两个，客户端读第三个时越界报「event execution error」。
战斗关打赢才算通关，通关标记给 0；没有任务的宝箱关（_type 2，540 关里 516 关）不战斗，Execute 就开：给 _rushGift（第一次再给 _clearGift），通关标记给 1；
没有任务的剧情关（_type 0，140 个活动剧情）也一样：客户端收到应答自己放剧情（PanelQuickBattle.Executed 读 _action 当剧情号），放完按通关标记弹首通奖励，服务器不推剧情；
有任务的宝箱关（24 关，任务靠 _trigger 完成，没有礼盒）和战斗关一样走旧代码）；然后由旧代码接任务、开战
（provider training_prepare 在拼完应答之后、training_run 在应答之后；这两个都是旧代码直接改状态，所以排在所有可能出错的步骤后面；开战失败只记日志，这时 AP 已经扣了，和旧实现一样没法回退）。失败应答 18 [18]。
Rush [关卡, 回数]：扫荡，规则和应答见 services/training_event.rush；应答 20 [错误码, 关卡, 总分队经验, 现在的进入次数, 购买次数]，strs[0] 是 GiftBoxResultInfo 的 JSON
{"currency": {...}, "item": {...}, "role": {...}}（反汇编 HandleRushReplyCmd：整数读到下标 4，写进 entrance 和 purchase；三个键都要有，缺了客户端报告界面空引用）；
分队经验在旧代码里（provider training_rushed，应答之后 ctx.defer）。
Sync：进面板要先做旧实现一直在这里做的几件事：结算上一场战斗挂起的奖励、每日次数复位（provider training_enter，应答要看到它们改完的状态）。
training_cleared：战斗关由桥记（legacy_bridge.install_training，胜利收尾时），宝箱关和没有任务的剧情关由 Execute 里的 TE.open_chest 记。
"""
import json
import logging

from ..ids import C_BACKPACK, C_ENERGY, C_TRAINING_EVENT, S_TRAINING_EVENT
from ..proto import MODULES
from ..services import achievement_count as AN
from ..services import bag as B
from ..services import currency as CUR
from ..services import energy as EN
from ..services.rewards import Rewards
from ..services import training_event as TE

M = MODULES["training_event"]
AVG_STAGE, REWARD_STAGE = 0, 2                                            # TrainingEventStageType：剧情、宝箱
SAVE_KEYS = TE.SAVE_KEYS
SENT_KEY = "_te_hidden"                                                   # 只在会话里（不落盘）：这个会话告诉过客户端的 hidden 关卡号
log = logging.getLogger(__name__)


def subscribe(events):
    events.on("new_day", new_day)


def new_day(ctx, day, previous):
    """换日（大乱闘换周、逐日放关、管理页改了的配置）：和这个会话上次告诉客户端的 hidden 比，多出来的推 Activate 22，没了的推 Inactivate 23。
    这个会话还没同步过（登录时 new_day 在 Sync 之前）就什么都不推，Sync 会发全量。"""
    sent = ctx.state(SENT_KEY)
    if sent is None or ctx.design is None:
        return
    now = ctx.clock.now().timestamp()
    want = TE.hidden_data(ctx.design, now)
    for rid in sorted(set(want) - set(sent)):
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Activate"]], [0, rid, want[rid]]], u64=[[0]], strs=[[]])
    for rid in sorted(set(sent) - set(want)):
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Inactivate"]], [0, rid]], u64=[[0]], strs=[[]])
    ctx.put(SENT_KEY, sorted(want))


def register(router):
    @router.route(S_TRAINING_EVENT, M.up["Sync"])
    def sync(ctx, rpc):
        rid = rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0
        ctx.legacy["training_enter"]()                                      # 旧代码直接改会话状态，先做完再取副本
        work = ctx.work(SAVE_KEYS, read=TE.READ)
        now = ctx.clock.now().timestamp()
        hidden = TE.hidden_data(ctx.design, now)
        ctx.put(SENT_KEY, sorted(hidden))
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Sync"]], [0, TE.panel_seconds(now)]], u64=[[rid]],
                 strs=[[json.dumps(TE.sync_data(work, hidden), separators=(",", ":"))]])

    @router.route(S_TRAINING_EVENT, M.up["Rush"])
    def rush(ctx, rpc):
        rid = rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0
        te = int(rpc.u32[1][0]) if len(rpc.u32) > 1 and rpc.u32[1] else 0
        times = int(rpc.u32[1][1]) if len(rpc.u32) > 1 and len(rpc.u32[1]) > 1 else 1
        ctx.legacy["training_enter"]()                                      # 和 Sync 一样：先结算上一场、复位每日次数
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
        ctx.defer(lambda: ctx.legacy["training_rushed"](te, result["exp"]) or [])

    @router.route(S_TRAINING_EVENT, M.up["Execute"])
    def execute(ctx, rpc):
        rid = rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0
        te = int(rpc.u32[1][0]) if len(rpc.u32) > 1 and rpc.u32[1] else 0
        ctx.legacy["training_enter"]()                                      # 和 Sync 一样：先结算上一场、复位每日次数
        work = ctx.work(TE.KEYS, read=TE.READ)
        now = ctx.clock.now().timestamp()
        chest = None
        try:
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
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Execute"]], [0, te, work["qb_entrance"][str(te)], 1 if chest else 0]], u64=[[rid]], strs=[[]])
        if chest:
            ctx.emit("count", what=AN.stage_cleared(ctx.design, TE.stage(ctx.design, te), chest["got"]["items"]))
            return                                                          # 没有任务的宝箱关、剧情关不战斗：到这里就完了
        ctx.legacy["training_prepare"](te)                                  # 旧代码直接改会话状态、立刻推包：放在所有可能出错的步骤之后，前面出错就什么都没发生

        def run():
            ctx.legacy["training_run"](te)
            return []
        ctx.defer(run)
