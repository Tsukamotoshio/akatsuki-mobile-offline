"""状态（PlayerStatus）：只有同步。登录同步时客户端发 Sync(256)，等 512 的 DataSegment 回来才算这个子系统同步完。

内容是状态池 {"pools": {}}：和旧实现一样给空的（离线版里还没有需要跨请求保存的状态效果）。
上行 PlayerStatusServerCmd(uint cmd)；下行 PlayerStatusClientCmd.Invoke(uint cmd, List<uint>, List<string>)。
"""
from ..ids import C_STATUS, S_STATUS

SYNC, SYNC_REPLY = 256, 512


def register(router):
    @router.route(S_STATUS, SYNC)
    def sync(ctx, rpc):
        ctx.send_segment(C_STATUS, SYNC_REPLY, '{"pools":{}}')
