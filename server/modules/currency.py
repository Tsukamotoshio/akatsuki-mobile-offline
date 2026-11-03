"""货币（PlayerCurrency）的同步请求。账本规则在 services/currency.py（多个模块共用）。

上行 PlayerCurrencyServerCmd(uint cmd)；下行 Invoke(uint cmd, List<int>, List<string>)：512 同步、513 更新一种。
"""
from ..ids import C_CURRENCY, S_CURRENCY
from ..services import currency as L


def register(router):
    @router.route(S_CURRENCY, L.SYNC)
    def sync(ctx, rpc):
        s = {"currencies": ctx.state("currencies", {})}
        payload = L.sync_payload(s)
        ctx.put("currencies", s["currencies"])
        ctx.send(C_CURRENCY, u32=[[L.SYNC_REPLY]], s32=[[]], strs=[[payload]])
