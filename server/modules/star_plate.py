"""星盘：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/08-后续实施手册.md 的 3f。
换选择槽 1 / 开槽 2。和星石一起做。
命令号和错误码：proto.MODULES["star_plate"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["star_plate"]
SAVE_KEYS = ()


def register(router):
    pass
