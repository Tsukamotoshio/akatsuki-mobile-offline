"""排行榜：骨架，还没有路由。现状：没人答。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 9 组（附录 B.7）。
多人功能：回空榜。
命令号和错误码：proto.MODULES["ranking"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["ranking"]
SAVE_KEYS = ()


def register(router):
    pass
