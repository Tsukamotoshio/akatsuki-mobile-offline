"""回归活动：没有自己的客户端命令，只订阅事件。规则和存档见 services/comeback。"""
import logging

from ..ids import C_BACKPACK, C_MAIL
from ..services import bag as B
from ..services import battle_flow as BF
from ..services import comeback as CB
from ..services import mail

SAVE_KEYS = (CB.KEY,)
READ = ("orbments",)
log = logging.getLogger(__name__)


def register(router):
    pass


def subscribe(events):
    events.on("new_day", new_day)
    events.on("battle_over", battle_over)


def new_day(ctx, day, previous):
    """登录时在各模块同步之前，入场券和关卡跟着同步过去，不另外推。"""
    if ctx.design is None:
        return
    work = ctx.work(CB.KEYS, read=READ)
    if back := CB.is_back(day, previous):
        CB.start(ctx.design, work, day)
        log.info("回归：上次登录 %s", previous)
    sent = CB.bonus(ctx.design, work, ctx.clock.now().timestamp())
    if back or sent:
        ctx.put_work(work)
    if sent:
        ctx.send(C_MAIL, **mail.notice(work))


def battle_over(ctx, booked, battle, how, reward):
    if booked["source"] != "training" or how != BF.WON:
        return
    work = ctx.work(B.STORE, read=("orbments", "backpack_buys", "ship_bonus"))
    if changes := CB.chosen(ctx.design, work, booked["te"]):
        ctx.put_work(work)
        u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
