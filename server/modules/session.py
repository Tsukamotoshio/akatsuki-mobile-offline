"""会话：心跳。登录在 net/session 和 modules/login。

上行 PlayerSessionServerCmd(uint cmd, ulong id)；下行 PlayerSessionClientCmd.Invoke(uint cmd, ulong id, List<uint>, List<string>)。
"""
from ..ids import C_SESSION, S_SESSION

HEARTBEAT_REQUEST, HEARTBEAT_REPLY = 16, 17


def register(router):
    @router.route(S_SESSION, HEARTBEAT_REQUEST)
    def heartbeat(ctx, rpc):
        ctx.send(C_SESSION, u32=[[HEARTBEAT_REPLY], []], u64=[[rpc.u64[0][0]]], strs=[[]])
