"""活动副本的列表（6a）。规则和 JSON 见 services/event_dungeon。

上行 EventDungeonServerCmd(cmd, id, List<uint>, List<string>)；下行第一个整数是错误码（0 成功），反汇编手游 PlayerEventDungeon.OnClientCmdReceived：
成功时只有 18（公开列表：第二个整数 = 数据收完了没有，strs[0] 是 JSON）、40（买钥匙次数）、48（买钥匙）带数据，其余应答只用来结束请求。
已接管：公开列表 17 → 18 [0, 1]（各难度剩余次数按今天的通关次数，见 services/dungeon_result）；私人列表 19 → 20 [0]（离线没有私人活动）；创建私人活动 23、邀请 25、加入 33 是多人的，回 WrongEventType。
解锁 21、开始加成 35、开始 37、买活动钥匙 41 在手游客户端里没有调用者（手游不用钥匙解锁，选关面板扣普通 AP），留给旧实现。
进出副本、楼层在地城模块（6b 起）。
"""
from ..core.clock import business_day
from ..ids import C_EVENT_DUNGEON, S_EVENT_DUNGEON
from ..proto import MODULES
from ..services import dungeon_result as DR
from ..services import event_dungeon as ED

M = MODULES["event_dungeon"]
SAVE_KEYS = ()
MULTIPLAYER = {"CreatePrivateEventReq": "CreatePrivateEventRply", "InviteFriendsReq": "InviteFriendsRply", "JoinPrivateEventReq": "JoinPrivateEventRply"}


def _rid(rpc):
    return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0


def register(router):
    @router.route(S_EVENT_DUNGEON, M.up["PublicEventListReq"])
    def public_list(ctx, rpc):
        now = ctx.clock.now()
        counts = DR.today_counts(ctx.state(DR.PASSES), business_day(now).isoformat())
        ctx.send(C_EVENT_DUNGEON, u32=[[M.down["PublicEventListRply"]], [0, 1]], u64=[[_rid(rpc)]],
                 strs=[[ED.list_json(ctx.design, now, counts)]])

    @router.route(S_EVENT_DUNGEON, M.up["PrivateEventListReq"])
    def private_list(ctx, rpc):
        ctx.send(C_EVENT_DUNGEON, u32=[[M.down["PrivateEventListRply"]], [0]], u64=[[_rid(rpc)]], strs=[[]])

    for up, down in MULTIPLAYER.items():
        def refuse(ctx, rpc, down=down):
            ctx.send(C_EVENT_DUNGEON, u32=[[M.down[down]], [M.errno["WrongEventType"]]], u64=[[_rid(rpc)]], strs=[[]])
        router.route(S_EVENT_DUNGEON, M.up[up])(refuse)
