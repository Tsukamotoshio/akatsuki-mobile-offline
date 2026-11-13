"""登录（读完存档之后）：记登录时间，推"会话建立"。

登录应答和读档是会话层做的（net/session.py），这里只处理进了游戏的第一件事：
  - login_times {"first": 首次登录, "last": 上次登录, "login": 这次登录}（epoch 秒）。通用同步发给客户端，
    手游 PlayerGeneral.IsFirstLoginToday 拿 last_login 和今天的重置时间比（只有街区的 Pandora 面板用；
    旧实现一直发 0，每次登录都算"今天第一次"）。登录印章是登录奖励模块管的，和这里无关；
  - NotifySessionEstablished：C_SESSION [1] + 服务器版本字符串，客户端收到才开始各模块同步。
    在它之前会话层另开一个事务发 login 事件（net/session.login_event）：登录时要做的一次性整理（存档自愈）订阅它，
    在各模块同步之前做完；订阅者出错只记日志，不挡进游戏。
版本字符串沿用旧实现（PC 版本号，手游上一直这样发，能正常进游戏）。不是 RPC，没有 register；会话层登录时调 enter。

跨日：业务日按 JST 06:00 换日（core/clock.business_day）。登录时和之后每个上行消息之前会话层都调一次 tick，
存档里记的 business_day 和现在不一样就发 new_day 事件，每日重置的模块订阅它。玩家挂着不动跨了日，下一个请求进来时补上。
"""
from ..core.clock import business_day
from ..ids import C_SESSION

SESSION_ESTABLISHED = 1
SERVER_VERSION = "1.9.6-213839"
SAVE_KEYS = ("login_times", "business_day")


def stamp(times, now):
    return {"first": times.get("first") or now, "last": times.get("login", 0), "login": now}


def tick(ctx):
    """业务日变了就记下新的并发 new_day（每个业务日只发一次）。"""
    today = business_day(ctx.clock.now()).isoformat()
    previous = ctx.state("business_day")
    if previous != today:
        ctx.put("business_day", today)
        ctx.emit("new_day", day=today, previous=previous)


def enter(ctx):
    ctx.put("login_times", stamp(ctx.state("login_times", {}), int(ctx.clock.now().timestamp())))
    ctx.send(C_SESSION, u32=[[SESSION_ESTABLISHED], []], u64=[[0]], strs=[[SERVER_VERSION]])
