"""登录（读完存档之后）：记登录时间，推"会话建立"。

登录应答和读档是会话层做的（net/session.py），这里只处理进了游戏的第一件事：
  - login_times {"first": 首次登录, "last": 上次登录, "login": 这次登录}（epoch 秒）。通用同步发给客户端，
    手游 PlayerGeneral.IsFirstLoginToday 拿 last_login 和今天的重置时间比（只有街区的 Pandora 面板用；
    旧实现一直发 0，每次登录都算"今天第一次"）。登录印章是登录奖励模块管的，和这里无关；
  - NotifySessionEstablished：C_SESSION [1] + 服务器版本字符串，客户端收到才开始各模块同步。
版本字符串沿用旧实现（PC 版本号，手游上一直这样发，能正常进游戏）。不是 RPC，没有 register；会话层登录时调 enter。
"""
from ..ids import C_SESSION

SESSION_ESTABLISHED = 1
SERVER_VERSION = "1.9.6-213839"
SAVE_KEYS = ("login_times",)


def stamp(times, now):
    return {"first": times.get("first") or now, "last": times.get("login", 0), "login": now}


def enter(ctx):
    ctx.put("login_times", stamp(ctx.state("login_times", {}), int(ctx.clock.now().timestamp())))
    ctx.send(C_SESSION, u32=[[SESSION_ESTABLISHED], []], u64=[[0]], strs=[[SERVER_VERSION]])
