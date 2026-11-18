"""公会：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 9 组（附录 B.6）。
做成单机版（一个人的公会）。
命令号和错误码：proto.MODULES["guild"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["guild"]
SAVE_KEYS = ()


def register(router):
    pass
