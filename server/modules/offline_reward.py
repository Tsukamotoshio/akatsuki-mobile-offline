"""放置ボーナス（手游独有）：同步、领取。规则和存档见 services/offline_reward。

上行 PlayerOfflineRewardServerCmd(cmd, List<int>)；下行 [[命令]] + [错误码] + [JSON]：
  1 → 17 [0] [OfflineRewardSyncData]
  2 [第几份，-1 是全部] → 18 [0] [OfflineRewardReceiveData]，先推背包 145、货币 513；客户端按礼盒号显示得到了什么。领不了回一份同步
高級在商城买，买完由 modules/mall 推 19 [0] [OfflineRewardHighGrantData]；HighCheck 3、HighGrant 4 客户端不发。命令号和错误码：proto.MODULES["offline_reward"]。
"""
import logging

from ..core.clock import JST
from ..ids import C_BACKPACK, C_MAIL, C_OFFLINE_REWARD, S_OFFLINE_REWARD
from ..proto import MODULES
from ..services import bag as B
from ..services import currency as CUR
from ..services import mail
from ..services import offline_reward as OR

M = MODULES["offline_reward"]
SAVE_KEYS = (OR.KEY,)
KEYS = (OR.KEY, "currencies", "mails", *B.STORE)
READ = ("orbments", "backpack_buys", "ship_bonus")
log = logging.getLogger(__name__)


def register(router):
    def send(ctx, name, text):
        ctx.send(C_OFFLINE_REWARD, u32=[[M.down[name]]], s32=[[0]], strs=[[text]])

    def today(ctx):
        now, work = ctx.clock.now().astimezone(JST), ctx.work(KEYS, read=READ)
        return now, work, OR.roll(ctx.design, work, now)

    @router.route(S_OFFLINE_REWARD, M.up["Sync"])
    def sync(ctx, rpc):
        now, work, st = today(ctx)
        mailed = mail.deliver(work, st["owed"], now.timestamp())
        ctx.put_work(work)
        send(ctx, "Sync", OR.sync_json(st, now))
        if mailed:
            ctx.send(C_MAIL, **mail.notice(work))

    @router.route(S_OFFLINE_REWARD, M.up["Receive"])
    def receive(ctx, rpc):
        now, work, st = today(ctx)
        index = rpc.s32[0][0] if rpc.s32 and rpc.s32[0] else OR.ALL
        try:
            got = OR.receive(ctx.design, work, st, now, index)
        except OR.Refused as e:
            log.info("放置ボーナス：%s", e)
            return send(ctx, "Sync", OR.sync_json(st, now))
        ctx.put_work(work)
        if got["changes"]:
            u32, u64, strs = B.change_rpcs(work, got["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in got["updates"]:
            index_, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index_, u32=u32, s32=s32, strs=strs)
        send(ctx, "Receive", OR.receive_json(st, index, got))
        if got["mailed"]:
            ctx.send(C_MAIL, **mail.notice(work))
