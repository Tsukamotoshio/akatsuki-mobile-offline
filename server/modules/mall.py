"""商城（PlayerMall）：同步、购买、记录。规则和存档见 services/mall。

上行 PlayerMallServerCmd(int cmd, List<int>, List<string>)，命令和整数都在 sint32 桶（没有请求 id）：
  1 同步 → 257 [月充值额 0] + [{"goods_dic": {行 id: {id, buy_times, handle_order, time_limit_starting_time}}}]（客户端按这个和本地 mall 表建商品列表）
  2 购买 [行 id, 客户端当前的已买次数, 价格, 货币种类]（每次买一份，后三个数只作参考，价格和货币以服务器的表为准）→ 成功推 259 [行 id]（客户端弹「获得 xx」）再推 257 刷新次数；失败 65535 [错误码, 行 id]
  3 记录 [数量]（客户端 RequestRecord，没有对应的下行命令）→ 回一份 257 同步
原版的购买是：客户端发 2 → 服务器回 258 → 客户端调 SDK 付款 → 付款成功后服务器推 259。离线版没有付款，服务器直接发货推 259，不回 258
（回了 258，客户端会去调 SDK 付款）。BC / 米拉标价的商品客户端不需要 SDK 就会发 2（实机验证）。
买之后：背包变化 145、货币更新、新角色的整套角色同步（同邮件）。
"""
import json
import logging

from ..core.clock import business_day
from ..ids import C_BACKPACK, C_MALL, S_MALL
from ..proto import MODULES
from ..services import bag as B
from ..services import currency as CUR
from ..services import mall as ML
from ..services.rewards import Rewards

M = MODULES["mall"]
log = logging.getLogger(__name__)
SYNC, BUY, RECORD = 1, 2, 3
SYNC_REPLY, BUY_REPLY, GRANT_REPLY, ERROR = 257, 258, 259, 65535
SAVE_KEYS = ML.SAVE_KEYS
KEYS = (*SAVE_KEYS, "roles_owned", "role_dupes", "role_base_gone", "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus",
        "role_luck", "role_locked", "orbments", "equip_items", "items", "item_slot_next", "role_max_extra", "role_book", "equip_lv", "equip_ovr",
        "star_plates", "kizuna", "currencies", "backpack_buys", "deploy", "team_sub", "_orbment_dirty")
READ = ("quests", "player_lv")                  # 触发器条件要读，不写回


def register(router):
    def send(ctx, cmd, ints, strs=()):
        ctx.send(C_MALL, s32=[[cmd], list(ints)], strs=[list(strs)])

    def sync(ctx, work=None):
        """同步应答。work 是这次请求已经改过的工作副本（买完之后的次数在里面；ctx.put 要等整个请求结束才落到会话里，重新取副本会看到旧的）。"""
        work = ctx.work(KEYS, read=READ) if work is None else work
        data = ML.valid_goods(ctx.design, work, ctx.clock.now().timestamp(), business_day(ctx.clock.now()))
        ctx.put("mall_start", work["mall_start"])
        send(ctx, SYNC_REPLY, [0], [json.dumps(data, separators=(",", ":"))])

    @router.route(S_MALL, SYNC)
    def sync_req(ctx, rpc):
        sync(ctx)

    @router.route(S_MALL, RECORD)
    def record(ctx, rpc):
        sync(ctx)

    @router.route(S_MALL, BUY)
    def buy(ctx, rpc):
        args = [int(x) for x in (rpc.s32[1] if len(rpc.s32) > 1 else [])]
        row_id = args[0] if args else 0                                    # 第 2 个数是客户端当前的已买次数（UIMallItem.RunPay 传的 BuyTimes），不是份数；每次买一份
        work = ctx.work(KEYS, read=READ)
        now = ctx.clock.now()
        try:
            result = ML.buy(ctx.design, work, row_id, 1, now.timestamp(), business_day(now), Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop")))
        except ML.Refused as e:
            log.info("商城购买 %s 没成功：%d", row_id, e.errno)
            return send(ctx, ERROR, [e.errno, row_id], [""])
        except Exception:
            log.exception("商城购买出错")
            return send(ctx, ERROR, [ML.UNKNOWN, row_id], [""])
        for key in KEYS:
            if key in work:
                ctx.put(key, work[key])
        if result["gave_roles"]:
            ctx.put("_orbment_dirty", True)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        if result["gave_roles"]:
            teams = ctx.legacy["roles_teams"](ctx.state("teams"))
            ctx.put("teams", teams)
            ctx.defer(lambda: ctx.legacy["roles_sync"](teams))
            ctx.defer(ctx.legacy["level_messages"])
            if result["roles"]:
                ctx.defer(lambda: ctx.legacy["roles_got"](result["roles"]) or [])
        send(ctx, GRANT_REPLY, [row_id])
        sync(ctx, work)
