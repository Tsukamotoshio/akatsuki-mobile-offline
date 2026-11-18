"""竞技场：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 8 组。
手游多 query_team 544。每周重置日见 services/schedule.crossed_weekly_reset。
命令号和错误码：proto.MODULES["arena"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["arena"]
SAVE_KEYS = ()


def register(router):
    pass
