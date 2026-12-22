"""APボーナス（手游独有）：同步、领取。规则和存档见 services/limited_reward。

上行 (cmd, 请求号, List<uint>)；下行 (cmd, 请求号, List<uint>, List<string>)，整数表第一个是错误码：
  1 → 17 [0] [{"received_time": {id: 时间}}]
  2 [id] → 18 [0, id, 领的时间]（时间都是 panel_seconds），先推体力 513；领不了回错误码 18
命令号和错误码：proto.MODULES["limited_reward"]。
"""
from ..core.clock import JST
from ..ids import C_ENERGY, C_LIMITED_REWARD, S_LIMITED_REWARD
from ..proto import MODULES
from ..services import energy as EN
from ..services import limited_reward as LR
from ..services.training_event import panel_seconds

M = MODULES["limited_reward"]
SAVE_KEYS = (LR.KEY,)


def register(router):
    def send(ctx, rpc, name, ints, strs=()):
        ctx.send(C_LIMITED_REWARD, u32=[[M.down[name]], ints], u64=[[rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0]], strs=[list(strs)])

    @router.route(S_LIMITED_REWARD, M.up["Sync"])
    def sync(ctx, rpc):
        send(ctx, rpc, "Sync", [0], [LR.sync_json(ctx.state(LR.KEY, {}))])

    @router.route(S_LIMITED_REWARD, M.up["Receive"])
    def receive(ctx, rpc):
        rid, now = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0, ctx.clock.now().astimezone(JST)
        work = ctx.work((LR.KEY, *EN.KEYS), read=("player_lv",))
        row, taken, ts = ctx.design.row("limited_reward", rid), work.setdefault(LR.KEY, {}), int(now.timestamp())
        if not row or not LR.receivable(row, taken.get(str(rid), 0), now):
            return send(ctx, rpc, "Receive", [M.errno["ReceiveError"]])
        for text in EN.grant(work, EN.Rules(ctx.design), EN.ACTION, row["_energy"], ts)[1]:
            ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[text]])
        taken[str(rid)] = ts
        ctx.put_work(work)
        send(ctx, rpc, "Receive", [0, rid, panel_seconds(ts)])
