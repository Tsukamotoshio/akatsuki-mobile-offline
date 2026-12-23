"""定时换货的商店（PlayerMarket）：ギルドショップ、武術大会ショップ。规则和存档见 services/market。

上下行都是 [[命令], [整数]] + [[字符串]]：
  272 → 528 [到下次换货的秒数] + {店: MarketShop} JSON
  273 花 BC 换货 [店] → 529 [店] + MarketShop JSON
  274 买 [店, version, 第几件（从 1 数）, 哪一段] → 530 [店, 第几件, 哪一段]，先推背包和货币；客户端自己把能买的次数减一
买不了、换不了：重发 528（多半是换货时间过了，客户端手里是旧货单），再回 65535 [141]。
"""
import json
import logging

from ..ids import C_BACKPACK, C_MARKET, S_MARKET
from ..proto import MODULES
from ..services import bag as B
from ..services import currency as CUR
from ..services import market as MK

M = MODULES["market"]
SAVE_KEYS = (MK.KEY,)
SECTION = 1                                          # B 段
log = logging.getLogger(__name__)


def register(router):
    def send(ctx, name, ints, data=None):
        ctx.send(C_MARKET, u32=[[M.down[name]], ints], strs=[[json.dumps(data, separators=(",", ":"))] if data else []])

    def send_all(ctx, work, now):
        send(ctx, "sync", [MK.seconds_left(now)], {str(shop): MK.shop_json(ctx.design, work[MK.KEY], shop) for shop in MK.shops() if shop != MK.GUILD or work.get("guild")})

    def route(name):
        def wrap(fn):
            def handler(ctx, rpc):
                now, work = ctx.clock.now(), ctx.work(MK.KEYS, read=MK.READ)
                work[MK.KEY] = st = MK.roll(work.get(MK.KEY), now)
                ints = list(rpc.u32[1]) if len(rpc.u32) > 1 else []
                try:
                    if name != "sync" and (not ints or ints[0] == MK.GUILD and not work.get("guild")):
                        raise MK.Refused("请求不对：%s" % ints)
                    fn(ctx, work, st, now, ints)
                except MK.Refused as e:
                    log.info("定时商店：%s", e)
                    send_all(ctx, work, now)
                    return send(ctx, "error", [M.errno["CooldownNotOver"]])
                ctx.put_work(work)
            handler.__qualname__ = "market." + name
            return router.route(S_MARKET, M.up[name])(handler)
        return wrap

    def paid(ctx, updates):
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    @route("sync")
    def sync(ctx, work, st, now, ints):
        send_all(ctx, work, now)

    @route("refresh")
    def refresh(ctx, work, st, now, ints):
        paid(ctx, MK.refresh(ctx.design, work, st, ints[0]))
        send(ctx, "refresh", ints[:1], MK.shop_json(ctx.design, st, ints[0]))

    @route("buy")
    def buy(ctx, work, st, now, ints):
        if len(ints) < 4 or ints[3] != SECTION:
            raise MK.Refused("请求不对：%s" % ints)
        shop, version, index, section = ints[:4]
        changes, updates = MK.buy(ctx.design, work, st, shop, version, index)
        u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        paid(ctx, updates)
        send(ctx, "buy", [shop, index, section])
