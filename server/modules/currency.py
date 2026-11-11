"""货币（PlayerCurrency）的同步请求。账本规则在 services/currency.py（多个模块共用）。

上行 PlayerCurrencyServerCmd(uint cmd)；下行 Invoke(uint cmd, List<int>, List<string>)（命令在 uint 桶，整数在 sint 桶）：
  256 同步 → 512；513 更新一种。
  511 服务器时间 → 767 [epoch 秒]：公告 / 活动面板（PanelPandora）每次打开都问，拿它判断活动时段。
  充值奖励相关三条，付费功能不做，先回"没有数据"，免得面板一直等（做充值页 4f 时换成真数据）：
    259 奖励表 → 515 [0]（1 = 有数据，字符串是表的 JSON）
    260 领取记录 → 516 [0]（1 = 有数据，字符串是 {键: 次数}）
    261 充值记录 → 517 [累计充值额]
"""
from ..ids import C_CURRENCY, S_CURRENCY
from ..services import currency as L

SERVER_TIME, SERVER_TIME_REPLY = 511, 767
INCENTIVE_TABLE, INCENTIVE_RECORD, CHARGE_RECORD = 259, 260, 261


def register(router):
    @router.route(S_CURRENCY, L.SYNC)
    def sync(ctx, rpc):
        s = {"currencies": ctx.state("currencies", {})}
        payload = L.sync_payload(s)
        ctx.put("currencies", s["currencies"])
        ctx.send(C_CURRENCY, u32=[[L.SYNC_REPLY]], s32=[[]], strs=[[payload]])

    @router.route(S_CURRENCY, SERVER_TIME)
    def server_time(ctx, rpc):
        ctx.send(C_CURRENCY, u32=[[SERVER_TIME_REPLY]], s32=[[int(ctx.clock.now().timestamp())]], strs=[[]])

    def no_data(cmd, reply):
        @router.route(S_CURRENCY, cmd)
        def handler(ctx, rpc):
            ctx.send(C_CURRENCY, u32=[[reply]], s32=[[0]], strs=[[]])

    for cmd, reply in ((INCENTIVE_TABLE, 515), (INCENTIVE_RECORD, 516), (CHARGE_RECORD, 517)):
        no_data(cmd, reply)
