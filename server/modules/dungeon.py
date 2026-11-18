"""地城：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6b – 6e、6h。
进出、交互、采掘和破坏箱、结算、断线续玩。命令号在 sint32 桶。
命令号和错误码：proto.MODULES["dungeon"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["dungeon"]
SAVE_KEYS = ()


def register(router):
    pass
