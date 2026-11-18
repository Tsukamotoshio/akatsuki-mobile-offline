"""挑战：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6g。
sync 272、fight 528、reward_get 529；表 challenge_reward_JAPAN。
命令号和错误码：proto.MODULES["challenge"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["challenge"]
SAVE_KEYS = ()


def register(router):
    pass
