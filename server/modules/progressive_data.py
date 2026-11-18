"""进度数据：骨架，还没有路由。现状：同步由桥代答空数据，更新没人答。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 9 组。
手游独有。Sync 1、Update 2；表 progressive_data。
命令号和错误码：proto.MODULES["progressive_data"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["progressive_data"]
SAVE_KEYS = ()


def register(router):
    pass
