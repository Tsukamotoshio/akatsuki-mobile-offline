"""星石：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/08-后续实施手册.md 的 3f。
嵌入 1 / 取出 2 / 强化 3。命令号没有 256 偏移，动手前先确认在哪个桶。
命令号和错误码：proto.MODULES["star_stone"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["star_stone"]
SAVE_KEYS = ()


def register(router):
    pass
