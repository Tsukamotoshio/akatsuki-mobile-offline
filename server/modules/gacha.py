"""扭蛋（PlayerGacha）。规则和存档见 services/gacha_pools（清单、同步数据）、services/gacha_draw（抽）和 services/gacha（概率）。
接管的：1 抽、3 抽过的角色、5 有效池、7 BOX 最后一个奖励、9 BOX 重置、12 池数据、25 次数记录；每日特价用过后推 15、新的一天推 16。
没有池用的不做：进度抽（17 / 18，_progressPrice 全是 0）、预抽 / 引き直し（20 – 24，_pregachaVersion 全是 0）。

上行 PlayerGachaServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke：
  5 → 6 [0, 池号…]      有效池。不能回空（客户端会走关闭路径并空引用），清单里至少有常驻池
  12 → 13 [0, 1] + [GachaDatas JSON]
  3 → 4 [0, 1] + [GachaBoxDic JSON]
  25 → 26 [0, 1] + [TimesRecord JSON]
  1 [池, 抽法, 次数, 保底券, 自动补购, 引き直し] → 2 [0, 0, 角色…] + [获得实例的 uid 数组 JSON, "", ""]；失败 2 [0, 错误码] + ["[]", "", ""]
    （1 不在开放时间、2 抽法不对、3 付不起、7 角色栏满（另弹文本 83）、11 箱子剩的不够）
    先同步角色表（新角色和複製体）再回 2：结算界面对每个 uid 取角色，表里没有会空引用。
  7 [池] → 8：成功 [0, 0, 角色 id] + [uid 数组 JSON]（客户端把第三个数当领到的角色 id 取 role 表；先发角色同步），失败 [0, 错误码, 池]；
  9 [池] → 10：成功 [0, 0, 池, 1]（第四个数是「清掉已抽记录」的标志，PC 版源码读它），失败 [0, 错误码, 池]。
  错误码：1 池不开（领过最后奖励的池也已不在清单里）、2 不能重置、6 BC 不够、8 还没抽空、9 这个池没有最后奖励。
命令号和错误码：proto.MODULES["gacha"]（从客户端枚举生成）。
"""
import json
import logging
import random

from ..core.clock import JST, business_day
from ..ids import C_BACKPACK, C_GACHA, S_GACHA
from ..proto import MODULES
from ..services import achievement_count as AN
from ..services import bag as B
from ..services import currency as CUR
from ..services import gacha_draw as GD
from ..services import gacha_pools as GP
from ..services.role_instances import GRANT_KEYS, full_message
from ..services.role_sync import push as push_roles

M = MODULES["gacha"]
log = logging.getLogger(__name__)
UNLOCK_GACHA, UNLOCK_BOX = 11, 14
SAVE_KEYS = ("gacha_draws", "gacha_role_draws", "gacha_box_taken", "gacha_daily", "gacha_last_one", "gacha_box_season")
KEYS = (*SAVE_KEYS, *GRANT_KEYS)
DRAW, VALID_IDS, DATA, HISTORY, TIMES_RECORD, LAST_ONE, RESET_BOX = 1, 5, 12, 3, 25, 7, 9
DRAW_REPLY, VALID_IDS_REPLY, DATA_REPLY, HISTORY_REPLY, TIMES_RECORD_REPLY, LAST_ONE_REPLY, RESET_BOX_REPLY = 2, 6, 13, 4, 26, 8, 10
DAILY, RESET_DAILY = 15, 16


def subscribe(events):
    events.on("new_day", new_day)
    events.on("quests_moved", quests_moved)


def quests_moved(ctx, finished):
    """任务完成后新解锁的卡池。"""
    if finished:
        now = ctx.work((), read=("quests",))
        for command, unlocked in ((UNLOCK_GACHA, GP.unlocked_rows), (UNLOCK_BOX, GP.unlocked_boxes)):
            for i in sorted({*unlocked(ctx.design, now)} - {*unlocked(ctx.design, ctx.session)}):
                ctx.send(C_GACHA, u32=[[command], [0, i]], strs=[[]])


def new_day(ctx, day, previous):
    """每日特价重新可用：清掉今天用过的记录，客户端那边推 16（一天内第一次用了才有东西可清）。"""
    if ctx.state("gacha_daily"):
        ctx.put("gacha_daily", [])
        ctx.send(C_GACHA, u32=[[RESET_DAILY], []], strs=[[]])


def register(router):
    def stamp(ctx):
        at = ctx.clock.now()
        return at.astimezone(JST).strftime("%Y%m%d%H%M"), business_day(at)

    def tidy(ctx):
        """回清单和记录之前，把关了的限定箱子的抽取记录清掉。返回清过的存档视图（这次请求结束才写回）。"""
        stale = GP.stale_boxes(ctx.design, ctx.session, stamp(ctx)[1])
        if stale:
            work = ctx.work(GP.BOX_RECORDS)
            for box_id in stale:
                GP.forget(work, box_id)
            ctx.put_work(work)
        return {**ctx.session, **{k: ctx.state(k) for k in GP.BOX_RECORDS}}

    def run(ctx, reply, op, label, error_reply):
        """抽和最后一个奖励共用：工作副本上算，成功才写回；发角色 / 背包 / 货币的更新，先同步角色表再回包。
        op(work) → result；reply(ctx, errno, result) 发应答；error_reply(ctx, errno) 发失败应答。"""
        work = ctx.work(KEYS, read=("quests",))                   # 卡池和行的解锁条件要读 quests：只读借来，不写回
        try:
            result = op(work)
        except GD.GachaError as e:
            log.info("%s失败：%s", label, e)
            if e.errno == GD.OVERFLOW:
                msg = full_message()
                ctx.send(msg[0], u32=msg[1], strs=msg[2])
            return error_reply(ctx, e.errno)
        except Exception:
            log.exception("%s出错", label)
            return error_reply(ctx, GD.WRONG_METHOD)
        ctx.put_work(work)
        if result.get("changes"):
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result.get("updates", ()):
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        if result.get("rolled"):
            push_roles(ctx)
        reply(ctx, 0, result)
        return result

    def draw_error(ctx, errno):
        ctx.send(C_GACHA, u32=[[DRAW_REPLY], [0, errno]], strs=[["[]", "", ""]])

    def draw_reply(ctx, errno, result):
        ctx.send(C_GACHA, u32=[[DRAW_REPLY], [0, errno, *result["rolled"]]], strs=[[json.dumps(list(result["uids"])), "", ""]])

    @router.route(S_GACHA, DRAW)
    def draw(ctx, rpc):
        a = [int(x) for x in (rpc.u32[1] if len(rpc.u32) > 1 else [])] + [0] * 6
        box_id, kind, number, sp_ticket, _auto_buy, retry = a[:6]
        now, day = stamp(ctx)

        def op(work):
            if retry:                                    # 引き直し（预抽）：表里没有池用
                raise GD.GachaError(GD.WRONG_METHOD, "引き直し没有对应的池")
            return GD.draw(ctx.design, work, box_id, kind, number, now, day, random, sp_ticket)
        result = run(ctx, draw_reply, op, "抽卡", draw_error)
        if result:
            if result["daily"]:
                ctx.send(C_GACHA, u32=[[DAILY], [0, box_id]], strs=[[]])
            ctx.emit("count", what=AN.drawn(ctx.design, result["rolled"]))
            ctx.emit("gacha_drawn")

    @router.route(S_GACHA, LAST_ONE)
    def last_one(ctx, rpc):
        box_id = int(rpc.u32[1][0]) if len(rpc.u32) > 1 and rpc.u32[1] else 0
        now, day = stamp(ctx)
        run(ctx, lambda c, errno, result: c.send(C_GACHA, u32=[[LAST_ONE_REPLY], [0, errno, *result["rolled"]]], strs=[[json.dumps(result["uids"])]]),
            lambda work: GD.last_one(ctx.design, work, box_id, now, day), "最后一个奖励",
            lambda c, errno: c.send(C_GACHA, u32=[[LAST_ONE_REPLY], [0, errno, box_id]], strs=[[]]))

    @router.route(S_GACHA, RESET_BOX)
    def reset_box(ctx, rpc):
        box_id = int(rpc.u32[1][0]) if len(rpc.u32) > 1 and rpc.u32[1] else 0
        now, day = stamp(ctx)
        run(ctx, lambda c, errno, result: c.send(C_GACHA, u32=[[RESET_BOX_REPLY], [0, errno, box_id, 1]], strs=[[]]),
            lambda work: GD.reset_box(ctx.design, work, box_id, now, day), "重置箱子",
            lambda c, errno: c.send(C_GACHA, u32=[[RESET_BOX_REPLY], [0, errno, box_id]], strs=[[]]))

    @router.route(S_GACHA, VALID_IDS)
    def valid_ids(ctx, rpc):
        ids = GP.valid_ids(ctx.design, tidy(ctx), *stamp(ctx))
        ctx.send(C_GACHA, u32=[[VALID_IDS_REPLY], [0, *ids]], strs=[[]])

    @router.route(S_GACHA, DATA)
    def data(ctx, rpc):
        ctx.send(C_GACHA, u32=[[DATA_REPLY], [0, 1]], strs=[[GP.data_json(ctx.design, tidy(ctx))]])

    @router.route(S_GACHA, HISTORY)
    def history(ctx, rpc):
        ctx.send(C_GACHA, u32=[[HISTORY_REPLY], [0, 1]], strs=[[GP.history_json(ctx.design, tidy(ctx))]])

    @router.route(S_GACHA, TIMES_RECORD)
    def times_record(ctx, rpc):
        ctx.send(C_GACHA, u32=[[TIMES_RECORD_REPLY], [0, 1]], strs=[[GP.times_record_json(tidy(ctx))]])
