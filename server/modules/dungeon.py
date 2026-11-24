"""地城。接管了 GET_LIST 6（选关面板的难度列表）；进出、交互、采掘和破坏箱、结算、断线续玩还在旧实现。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6b – 6e、6h。命令号在 sint32 桶。
命令号和错误码：proto.MODULES["dungeon"]（从客户端枚举生成）；下行命令号客户端是常量（DungeonRpcClientCmd，枚举没导出），用到哪个写哪个。
GET_LIST [实例] → REPLY_LIST 262 [实例] + strs[0] = InstanceListData 列表的 JSON（反汇编手游 ReplyInstanceListHandler：
intargs[0] 是实例、strargs[0] 交给 InstanceListHolder.AccessList，和 PC 同）。手游的地城是活动副本和教学用的ジオフロント，副本 → 难度的对应见 services/event_dungeon.SECTIONS。
"""
from ..ids import C_DUNGEON, S_DUNGEON
from ..proto import MODULES
from ..services import event_dungeon as ED

M = MODULES["dungeon"]
SAVE_KEYS = ()
REPLY_LIST = 262


def register(router):
    @router.route(S_DUNGEON, M.up["GET_LIST"])
    def get_list(ctx, rpc):
        instance = int(rpc.s32[1][0]) if len(rpc.s32) > 1 and rpc.s32[1] else 0
        ctx.send(C_DUNGEON, s32=[[REPLY_LIST], [instance]], strs=[[ED.instance_list_json(instance, ctx.state("dgn_cleared"))]])
