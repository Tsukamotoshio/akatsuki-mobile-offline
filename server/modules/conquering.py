"""試練の道（讨伐）：同步、编成、出击、领奖、リセット。规则和协议见 services/conquering。
分出胜负就记账，客户端回面板之前要的消息等玩家点完结算再推。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 W4c-5。命令号和错误码：proto.MODULES["conquering"]（从客户端枚举生成）。
"""
import logging

from ..core.clock import business_day
from ..core.context import utf8_chunks
from ..core.errors import GameError
from ..ids import C_BACKPACK, C_CONQUERING, S_CONQUERING
from ..net.rpc import Rpc
from ..proto import MODULES
from ..services import bag as B
from ..services import battle_flow as BF
from ..services import conquering as CQ
from ..services import currency as CUR
from ..services.battle import start as BS
from ..services.battle import state as S
from ..services.battle.hero import Heroes
from ..services.craft import Crafts, craft_data
from ..services.rewards import Rewards
from ..services.role_data import RoleData

M = MODULES["conquering"]
D = M.down
SAVE_KEYS = (CQ.KEY,)
log = logging.getLogger(__name__)


def sync_messages(st, request=0):
    """整份同步 [(u32, u64, strs)]。"""
    return pieces("Sync", CQ.sync_json(st), request)


def pieces(name, text, request):
    """分片的应答：[0, 第几片, 一共几片] + [一片]。"""
    chunks = utf8_chunks(text)
    return [([[D[name]], [0, i, len(chunks)]], [[request]], [[chunk]]) for i, chunk in enumerate(chunks, 1)]


def _request(rpc):
    return [rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0]


def battle_over(ctx, booked, battle, how, reward):
    if booked["source"] == CQ.KEY:
        st = CQ.roll(ctx.state(CQ.KEY), business_day(ctx.clock.now()))
        CQ.settle(st, battle, S.winner(battle))
        ctx.put(CQ.KEY, st)


def battle_closed(ctx, booked, result):
    if booked["source"] == CQ.KEY:
        st = ctx.state(CQ.KEY)
        for u32, u64, strs in [([[D["BattleEnd"]], [0, st["stage"]]], [[0]], [[]]), *sync_messages(st)]:
            ctx.send(C_CONQUERING, u32=u32, u64=u64, strs=strs)


def subscribe(events):
    events.on("battle_over", battle_over)
    events.on("battle_closed", battle_closed)


def register(router):
    def route(name, need=0):
        """need：至少要几个参数。fn(ctx, 今天的状态, 参数, rpc) → None（自己发了）或者 (整数, 字符串)；抛 Refused 回错误码。"""
        def wrap(fn):
            @router.route(S_CONQUERING, M.up[name])
            def handler(ctx, rpc):
                args = [int(x) for x in rpc.u32[1]] if len(rpc.u32) > 1 else []
                try:
                    if len(args) < need:
                        raise CQ.Refused("参数不够 %s" % args)
                    ints, strs = fn(ctx, CQ.roll(ctx.state(CQ.KEY), business_day(ctx.clock.now())), args, rpc)
                except CQ.Refused as e:
                    log.info("試練の道 %s：%s", name, e)
                    error = M.errno.get(name + "Error")
                    ctx.send(C_CONQUERING, u32=[[D[name]], [error or M.errno["RestartError"]]], u64=[_request(rpc)], strs=[[]])
                    if not error:                                  # 没有自己的错误码：上一条只弹提示；CooldownNotOver 按命令号解除「发送中」，不然一直 Loading
                        ctx.send(C_CONQUERING, u32=[[M.up[name]], [M.errno["CooldownNotOver"]]], u64=[_request(rpc)], strs=[[]])
                    return None
                if ints is not None:
                    ctx.send(C_CONQUERING, u32=[[D[name]], [0, *ints]], u64=[_request(rpc)], strs=[strs])
            handler.__qualname__ = "conquering." + name
            return fn
        return wrap

    def ready(ctx, st):
        """编成去掉已经不在的，敌人排好。"""
        CQ.prune(ctx.design, ctx.session, st)
        CQ.fill(ctx.design, Heroes(ctx.design), Crafts(ctx.design), RoleData(ctx.design), craft_data(ctx.design, ctx.session), ctx.session, st)
        ctx.put(CQ.KEY, st)

    def currency(ctx, updates):
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    def send(ctx, messages):
        for u32, u64, strs in messages:
            ctx.send(C_CONQUERING, u32=u32, u64=u64, strs=strs)
        return None, None

    @route("Sync")
    def sync(ctx, st, args, rpc):
        ready(ctx, st)
        return send(ctx, sync_messages(st, _request(rpc)[0]))

    @route("NewRound")
    def new_round(ctx, st, args, rpc):
        """客户端没有敌人数据时发。"""
        ready(ctx, st)
        return [], [CQ.sync_json(st)]

    @route("TeamEdit")
    def team_edit(ctx, st, args, rpc):
        CQ.edit(ctx.design, ctx.session, st, [[uid for uid in text.split(",") if uid] for text in (rpc.strs[0] if rpc.strs else [])])
        ctx.put(CQ.KEY, st)
        return [], [CQ.team_json(st)]

    @route("BattleStart", 2)
    def battle_start(ctx, st, args, rpc):
        stage, team = args[:2]
        if ctx.session.get("in_battle"):
            raise CQ.Refused("正在战斗，忽略重复的出击")
        ready(ctx, st)
        CQ.check(st, stage, team)
        if not st["count"]:                                        # 三队都从这一刻冻结
            owned = CQ.eligible(ctx.design, ctx.session)
            members = [(owned[uid], uid) for uids in st["teams"].values() for uid in uids]
            st["kits"] = {kit["role"]["uid"]: kit for kit in BS.kits(ctx.design, RoleData(ctx.design), ctx.session, members, Crafts(ctx.design), craft_data(ctx.design, ctx.session))}
        spec, side = CQ.sortie(st, stage, team)
        ctx.put(CQ.KEY, st)
        log.info("試練の道第 %d 关，第 %d 队出击：%s，敌人 %s", stage, team, side["starters"] + side["bench"], spec["roles"])
        ctx.send(C_CONQUERING, u32=[[D["BattleStart"]], [0, stage]], u64=[_request(rpc)], strs=[[]])
        if not BF.begin(ctx, spec, side):
            raise GameError("开不了战", Rpc.make(C_CONQUERING, u32=[[D["BattleStart"]], [M.errno["BattleStartError"]]], u64=[_request(rpc)], strs=[[]]))
        return None, None

    @route("Reward", 1)
    def reward(ctx, st, args, rpc):
        work = ctx.work(CQ.CLAIM_KEYS, read=CQ.CLAIM_READ)
        gift, got, changes, updates = CQ.claim(ctx.design, work, st, args[0], Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop")))
        ctx.put_work(work)
        ctx.put(CQ.KEY, st)
        if changes:
            u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        currency(ctx, updates)
        log.info("試練の道领了第 %d 关的奖励：%s", args[0], got)
        return [args[0], gift], [CQ.dumps({"currency": got["currency"], "item": got["items"], "role": got["roles"]})]

    def restart(paid):
        def fn(ctx, st, args, rpc):
            work = ctx.work(CQ.RESET_KEYS)
            updates = CQ.reset(ctx.design, work, st, paid)
            ctx.put_work(work)
            ready(ctx, st)
            currency(ctx, updates)
            log.info("試練の道重置（%s）：今天第 %d 次，免费还剩 %d", "BC" if paid else "免费", st["used"], CQ.credit(st))
            return [], [CQ.sync_json(st)]
        return fn

    route("Restart")(restart(False))
    route("BCRestart")(restart(True))

    @route("RecommendTeam")
    def recommend(ctx, st, args, rpc):
        return send(ctx, pieces("RecommendTeam", CQ.recommend_json(args[0] if args else 1), _request(rpc)[0]))
