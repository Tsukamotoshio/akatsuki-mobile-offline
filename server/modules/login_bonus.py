"""登录奖励：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/08-后续实施手册.md 的 4b。
同步 1、确认 17、新手 33；表 login_bonus。换日订阅 new_day 事件（core/events.py）。
命令号和错误码：proto.MODULES["login_bonus"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["login_bonus"]
SAVE_KEYS = ()


def register(router):
    pass
