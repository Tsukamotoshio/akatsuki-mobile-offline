"""远征：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 8 组。
出发前检查角色不在编成里（和编成模块互查，走事件或桥，不直接 import）。
命令号和错误码：proto.MODULES["expedition"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["expedition"]
SAVE_KEYS = ()


def register(router):
    pass
