"""フェスティバル（PlayerBeginnerCarnival，手游独有）：同步、领取、开始。规则、计数来源和存档见 services/beginner_carnival。

上行 (uint cmd, ulong 请求号, List<uint>)：1 同步、2 领取 [任务 id]、3 开始。
下行 (uint cmd, ulong 请求号, List<uint>, List<string>)：整数表第一个是错误码（0 成功）
  17 同步、19 开始：字符串是 BeginnerCarnivalSyncData {start_time, remain_time（秒）, received_table {任务 id: 领取时间}}
  18 领取：整数表 [错误码, 任务 id, 领取时间]，先推背包 145、货币 513。出错也带齐三个数
客户端打开面板时 start_time 为 0 就发开始，否则发同步（PanelBeginnerCarnival.OnPanelEnable）。活动没有期限，remain_time 给 0，客户端收不收入口只看领没领完。
"""
import json
import logging

from ..ids import C_BACKPACK, C_BEGINNER_CARNIVAL, S_BEGINNER_CARNIVAL
from ..services import bag as B
from ..services import beginner_carnival as BC
from ..services import currency as CUR

SYNC, RECEIVE, START = 1, 2, 3
SYNC_REPLY, RECEIVE_REPLY, START_REPLY = 17, 18, 19
OK, RECEIVE_ERROR = 0, 18
SAVE_KEYS = (BC.KEY,)
KEYS = (BC.KEY, "achv_rewarded", "currencies", "items", "item_slot_next")
READ = ("achievements", "orbments", "backpack_buys", "ship_bonus",
        "roles_owned", "role_base_gone", "role_dupes", "role_uid_override", "role_max_extra")
log = logging.getLogger(__name__)


def sync_payload(state):
    return json.dumps({"start_time": int(state.get("start") or 0), "remain_time": 0,
                       "received_table": state.get("received") or {}}, separators=(",", ":"))


def register(router):
    def reply(ctx, rpc, cmd, ints, text=""):
        ctx.send(C_BEGINNER_CARNIVAL, u32=[[cmd], ints], u64=[[rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0]], strs=[[text]])

    @router.route(S_BEGINNER_CARNIVAL, SYNC)
    def sync(ctx, rpc):
        ctx.legacy["achv_sync"]()                                   # 等级、任务这些不在事件里计数的，打开面板时补授
        reply(ctx, rpc, SYNC_REPLY, [OK], sync_payload(ctx.state(BC.KEY, {})))

    @router.route(S_BEGINNER_CARNIVAL, START)
    def start(ctx, rpc):
        ctx.legacy["achv_sync"]()
        state = ctx.state(BC.KEY, {})
        if not state.get("start"):                   # 只记第一次（连点、重发都不改）
            state["start"] = int(ctx.clock.now().timestamp())
            ctx.put(BC.KEY, state)
        reply(ctx, rpc, START_REPLY, [OK], sync_payload(state))

    @router.route(S_BEGINNER_CARNIVAL, RECEIVE)
    def receive(ctx, rpc):
        rid, ts, work = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0, int(ctx.clock.now().timestamp()), ctx.work(KEYS, read=READ)
        try:
            got = BC.receive(ctx.design, work, rid, ts)
        except BC.Refused as e:
            log.info("フェスティバル %s 领不了：%s", rid, e)
            return reply(ctx, rpc, RECEIVE_REPLY, [RECEIVE_ERROR, rid, 0])
        ctx.put_work(work)
        if got["changes"]:
            u32, u64, strs = B.change_rpcs(work, got["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in got["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        reply(ctx, rpc, RECEIVE_REPLY, [OK, rid, ts])
        if got["achievement"]:
            ctx.defer(lambda: ctx.legacy["achv_claimed"]([{"aid": got["achievement"], "level": 0, "energy": None, "new_roles": []}]) or [])
