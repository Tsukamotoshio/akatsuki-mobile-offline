"""任务：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 5a。
Sync 256、Start 257、Complete 258、Abort 259 和各步骤推送；存档键 quests 沿用。
命令号和错误码：proto.MODULES["quest"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["quest"]
SAVE_KEYS = ()


def register(router):
    pass
