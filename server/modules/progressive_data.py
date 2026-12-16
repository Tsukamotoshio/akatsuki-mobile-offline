"""进度数据（手游独有）：同步 Sync 1 → 99、更新 Update 2 → 98。规则、存档和 JSON 见 services/progressive_data。
无限之塔买钥匙前客户端先发 Update [设计号]，等应答到了才按次数算价格、弹确认框（反汇编 PanelEndlessTower.HandleKeyNotEnough）。
上行 (uint 命令, List<uint>, List<string>)，没有请求 id；下行同样。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6g-1b-2。
"""
from ..ids import C_PROGRESSIVE_DATA, S_PROGRESSIVE_DATA
from ..proto import MODULES
from ..services import progressive_data as PD

M = MODULES["progressive_data"]
SAVE_KEYS = (PD.KEY,)


def register(router):
    @router.route(S_PROGRESSIVE_DATA, M.up["Sync"])
    def sync(ctx, rpc):
        ctx.send(C_PROGRESSIVE_DATA, u32=[[M.down["SyncReply"]], []], strs=[[PD.sync_json({PD.KEY: ctx.state(PD.KEY)})]])

    @router.route(S_PROGRESSIVE_DATA, M.up["Update"])
    def update(ctx, rpc):
        pid = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        ctx.send(C_PROGRESSIVE_DATA, u32=[[M.down["UpdateReply"]], []], strs=[[PD.entry_json({PD.KEY: ctx.state(PD.KEY)}, pid)]])
