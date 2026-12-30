"""登录奖励（PlayerLoginBonus）：同步、领取当天奖励、新手奖励。规则和存档见 services/login_bonus。

上行 PlayerLoginBonusServerCmd(uint cmd, ulong id, List<uint>)；id 是客户端托管 AsyncOp 的 id，原样回传：
  1 同步 → 2 [0] + [同步 JSON]
  17 领取 [组] → 18 [0 成功 / 1 失败, 组]（客户端按第二个数标记这个组已领）。奖励是发进邮箱的一封邮件（领取走 4a 邮件）
  33 新手奖励 → 34 [0]（手游表里新手奖励组 1001 / 1002 各一行，是登录后弹的横幅，关掉时发这条；只回应答不发东西）
"""
from ..ids import C_LOGIN_BONUS, C_MAIL, S_LOGIN_BONUS
from ..proto import MODULES
from ..services import login_bonus as LB
from ..services import mail

M = MODULES["login_bonus"]
SYNC, CHECKED, BEGINNER = 1, 17, 33
SAVE_KEYS = ()
SEEN = "_beginner_banner_seen"                              # 会话里：每次登录只弹一次（下划线开头：断线续玩不带过去）


def register(router):
    def rid(rpc):
        return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0

    @router.route(S_LOGIN_BONUS, SYNC)
    def sync(ctx, rpc):
        s = {"login_bonus": ctx.state("login_bonus", {})}
        payload = LB.sync_json(ctx.design, s, ctx.clock.now(), bool(ctx.session.get(SEEN)))
        ctx.put("login_bonus", s["login_bonus"])
        ctx.send(C_LOGIN_BONUS, u32=[[2], [0]], u64=[[rid(rpc)]], strs=[[payload]])

    @router.route(S_LOGIN_BONUS, CHECKED)
    def checked(ctx, rpc):
        group = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        s = {"login_bonus": ctx.state("login_bonus", {}), "mails": ctx.state("mails", [])}
        before = len(s["mails"])
        ok = LB.check(ctx.design, s, group, ctx.clock.now())
        ctx.put("login_bonus", s["login_bonus"])
        ctx.put("mails", s["mails"])
        ctx.send(C_LOGIN_BONUS, u32=[[18], [0 if ok else 1, group]], u64=[[rid(rpc)]], strs=[[""]])
        if ok and len(s["mails"]) != before:                      # 新来了一封：红点（未读数）马上更新
            ctx.send(C_MAIL, **mail.notice(s))

    @router.route(S_LOGIN_BONUS, BEGINNER)
    def beginner(ctx, rpc):
        ctx.session[SEEN] = True
        ctx.send(C_LOGIN_BONUS, u32=[[34], [0]], u64=[[rid(rpc)]], strs=[[""]])
