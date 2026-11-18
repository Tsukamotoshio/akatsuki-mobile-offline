"""限时奖励：骨架，还没有路由。现状：同步由桥代答空数据，领取没人答。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 9 组。
手游独有。Sync 1、Receive 2；表 limited_reward。
命令号和错误码：proto.MODULES["limited_reward"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["limited_reward"]
SAVE_KEYS = ()


def register(router):
    pass
