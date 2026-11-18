"""活动副本：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6a。
手游的地城只有活动副本。哪个开着问 services/schedule.is_active("event_dungeon", id)（三种秘境按星期轮换）。
命令号和错误码：proto.MODULES["event_dungeon"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["event_dungeon"]
SAVE_KEYS = ()


def register(router):
    pass
