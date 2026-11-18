"""无限之塔：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6g。
命令号在 sint32 桶，没有枚举。哪座塔开着问 services/schedule.open_towers；体力类型 4096、5001 – 5004。
命令号和错误码：proto.MODULES["endless_tower"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["endless_tower"]
SAVE_KEYS = ()


def register(router):
    pass
