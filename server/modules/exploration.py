"""街区和世界地图：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 5c。
Sync 16、各种 Switch、DistrictEventCheck 32、WorldEventCheck 128。
命令号和错误码：proto.MODULES["exploration"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["exploration"]
SAVE_KEYS = ()


def register(router):
    pass
