"""新手嘉年华（PlayerBeginnerCarnival，游戏里叫「フェスティバル」）：手游独有，旧实现没有。

现在是骨架：同步和"开始"能用（第一次打开面板时客户端发开始，服务器记下开始时间），领取回错误。
内容在第 9 组做（本地 docs/mobile/07-进度与实施手册.md F.2）：beginner_carnival 表 7 个阶段，每阶段 12 个任务 + 1 个全清奖励，
任务条件是成就（类型 8），所以排在成就模块之后。还没查清的：remain_time 倒计时从哪里算起（先给 0；
客户端判断活动要不要收起只看奖励领没领完，BeginnerCarnivalUtil.IsCarrivalNeedClose，不看它）。

上行 (uint cmd, ulong 请求号, List<uint>)：1 同步、2 领取 [任务 id]、3 开始。
下行 (uint cmd, ulong 请求号, List<uint>, List<string>)：整数表第一个是错误码（0 成功）
  17 同步、19 开始：字符串是 BeginnerCarnivalSyncData {start_time, remain_time（秒）, received_table {任务 id: 领取时间}}
  18 领取：整数表 [错误码, 任务 id, 领取时间]
客户端打开面板时 start_time 为 0 就发开始，否则发同步（PanelBeginnerCarnival.OnPanelEnable）。
存档键 beginner_carnival = {"start": 开始时间（epoch 秒）, "received": {任务 id: 领取时间}}。
"""
import json

from ..ids import C_BEGINNER_CARNIVAL, S_BEGINNER_CARNIVAL

SYNC, RECEIVE, START = 1, 2, 3
SYNC_REPLY, RECEIVE_REPLY, START_REPLY = 17, 18, 19
OK, RECEIVE_ERROR = 0, 18
SAVE_KEYS = ("beginner_carnival",)


def sync_payload(state):
    return json.dumps({"start_time": int(state.get("start") or 0), "remain_time": 0,
                       "received_table": state.get("received") or {}}, separators=(",", ":"))


def register(router):
    def reply(ctx, rpc, cmd, errno, text=""):
        ctx.send(C_BEGINNER_CARNIVAL, u32=[[cmd], [errno]], u64=[[rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0]],
                 strs=[[text]])

    @router.route(S_BEGINNER_CARNIVAL, SYNC)
    def sync(ctx, rpc):
        reply(ctx, rpc, SYNC_REPLY, OK, sync_payload(ctx.state("beginner_carnival", {})))

    @router.route(S_BEGINNER_CARNIVAL, START)
    def start(ctx, rpc):
        state = ctx.state("beginner_carnival", {})
        if not state.get("start"):                   # 只记第一次（连点、重发都不改）
            state["start"] = int(ctx.clock.now().timestamp())
            ctx.put("beginner_carnival", state)
        reply(ctx, rpc, START_REPLY, OK, sync_payload(state))

    @router.route(S_BEGINNER_CARNIVAL, RECEIVE)
    def receive(ctx, rpc):
        # 成功应答是 [0, 任务 id, 领取时间]；出错也带齐三个数，客户端不管先读哪个都不会越界
        task = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        ctx.send(C_BEGINNER_CARNIVAL, u32=[[RECEIVE_REPLY], [RECEIVE_ERROR, task, 0]],
                 u64=[[rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0]], strs=[[""]])
