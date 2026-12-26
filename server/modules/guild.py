"""公会（PlayerGuild）：一个人的公会。规则和存档见 services/guild。

上下行都是 [[命令], [整数]] + [[字符串]]。上行（整数；字符串）→ 下行：
  272 → 528：没有公会 [0]；有 [1, 发动着的设施…, 今天还能投资几次] + GuildInfo JSON
  273 创建 [所在地]；名字、介绍、LineID → 529 [还能投资几次] + GuildInfo，再发成员名单（客户端按它找自己的役职）
  278 退出 → 534；279 解散 → 535；306 成员 → 562（分片）；307 申请名单 → 562，空的（没有公会时这两个不回：客户端登录、开レイドバトル时不看有没有公会就问，回错误会弹窗）；304 检索 → 560，空的 JSON 列表
  281 投资 [0, 设施, 货币, 次数, 货币, 次数…] → 537 [0, 设施, 等级, 经验, 得到的经验, 还能投资几次] + 自己的 uid
  288 发动 [设施, 开] → 544 [设施, 1]，停止 [设施]；291 役职名（6 个字符串）→ 547 同样的
  308 编辑：[2, 所在地] + 介绍、LineID → 563 同样的；[3] + 掲示板 → 563 [3, 时间] + 内容
  274 申请、276 审批、277 除名、280 任命：没有别人，回 65535 [错误码]
"""
import logging

from ..core.clock import business_day
from ..core.context import uid_of
from ..ids import C_GUILD, S_GUILD
from ..proto import MODULES
from ..services import currency as CUR
from ..services import guild as G
from ..services import quest as Q
from ..services import strength as ST

M = MODULES["guild"]
SAVE_KEYS = G.KEY, G.DONATE
INTRO, BOARD = 2, 3
log = logging.getLogger(__name__)


def register(router):
    def send(ctx, name, ints=(), strs=()):
        ctx.send(C_GUILD, u32=[[M.down[name]], list(ints)], strs=[list(strs)])

    def route(name):
        def wrap(fn):
            def handler(ctx, rpc):
                ints = list(rpc.u32[1]) if len(rpc.u32) > 1 else []
                strs = list(rpc.strs[0]) if rpc.strs else []
                work = ctx.work(G.KEYS, read=G.READ + ("quests",))
                try:
                    fn(ctx, work, ints, strs)
                except G.Refused as e:
                    log.info("公会：%s", e)
                    return send(ctx, "error", [e.errno])
                ctx.put_work(work)
            handler.__qualname__ = "guild." + name
            return router.route(S_GUILD, M.up[name])(handler)
        return wrap

    def left(ctx, work):
        return G.donations_left(work, business_day(ctx.clock.now()))

    def members(ctx, work):
        for index, u32, strs in G.member_rpcs(work, ctx.clock.now(), ST.total(ctx.design, ctx.session)):
            ctx.send(index, u32=u32, strs=strs)

    def paid(ctx, updates):
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    def progress(ctx, work, **exp):
        level, techs = G.standing(ctx.design, work.get(G.KEY))
        ctx.emit("count", what=exp, best={"cum_guild_lv": level, **{"cum_guild_tech%d" % lv: sum(t >= lv for t in techs) for lv in range(2, 6)}})

    @route("sync")
    def sync(ctx, work, ints, strs):
        g = work.get(G.KEY)
        if not g:
            return send(ctx, "sync", [0])
        send(ctx, "sync", [1, *G.active(G.builds(ctx.design, g)), left(ctx, work)], [G.info_json(ctx.design, work)])
        members(ctx, work)
        progress(ctx, work)

    @route("create")
    def create(ctx, work, ints, strs):
        name, ad, qq = (strs + ["", "", ""])[:3]
        done = (Q.get(work, G.QUEST) or {}).get("status") == Q.COMPLETED
        paid(ctx, G.create(ctx.design, work, ctx.clock.now(), done, ints[0] if ints else 0, name, ad, qq))
        send(ctx, "create", [left(ctx, work)], [G.info_json(ctx.design, work)])
        members(ctx, work)
        progress(ctx, work)

    @route("quit")
    def quit_(ctx, work, ints, strs):
        G.leave(work)
        send(ctx, "quit")

    @route("disband")
    def disband(ctx, work, ints, strs):
        G.leave(work)
        send(ctx, "disband", strs=[""])

    @route("donate")
    def donate(ctx, work, ints, strs):
        if len(ints) < 4 or ints[0] != 0:
            raise G.Refused("donate_fail", "请求不对：%s" % ints)
        group = ints[1]
        got = G.donate(ctx.design, work, business_day(ctx.clock.now()), group, list(zip(ints[2::2], ints[3::2])))
        paid(ctx, got["updates"])
        send(ctx, "donate", [0, group, got["lv"], got["xp"], got["gained"], left(ctx, work)], [uid_of(work)])
        progress(ctx, work, **{"guild_exp" if group == G.HALL else "guild_tech_exp": got["gained"]})

    @route("build_set")
    def build_set(ctx, work, ints, strs):
        if not ints:
            raise G.Refused("other_error", "没有说哪个设施")
        on = len(ints) > 1 and ints[1] > 0
        G.set_active(ctx.design, work, ints[0], on)
        send(ctx, "build_set", [ints[0], 1] if on else [ints[0]])

    @route("set_rank_label")
    def set_rank_label(ctx, work, ints, strs):
        G.set_labels(work, strs)
        send(ctx, "set_rank_label", strs=strs)

    @route("edit")
    def edit(ctx, work, ints, strs):
        kind, now = ints[0] if ints else 0, int(ctx.clock.now().timestamp())
        if kind == INTRO and len(ints) > 1 and len(strs) > 1:
            G.edit(work, area=ints[1], ad_text=strs[0], qq=strs[1])
            send(ctx, "edit", [INTRO, ints[1]], strs[:2])
        elif kind == BOARD and strs:
            G.edit(work, comment=strs[0], editTime=now)
            send(ctx, "edit", [BOARD, now], strs[:1])
        else:
            raise G.Refused("other_error", "编辑请求不对：%s" % ints)

    @route("member_list")
    def member_list(ctx, work, ints, strs):
        if work.get(G.KEY):
            members(ctx, work)

    @route("apply_list")
    def apply_list(ctx, work, ints, strs):
        if work.get(G.KEY):
            send(ctx, "members", strs=["1"])
            send(ctx, "members", [0, int(ctx.clock.now().timestamp())], ["{}", "[]"])

    @route("search")
    def search(ctx, work, ints, strs):
        send(ctx, "search", strs=["[]"])

    for name in ("apply", "check", "kick", "set_rank"):
        @route(name)
        def alone(ctx, work, ints, strs):
            raise G.Refused("guild_nil", "没有别的公会和成员")
