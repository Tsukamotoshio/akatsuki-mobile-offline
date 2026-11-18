"""分队等级：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 1b（附录 K.4）。
只有同步 256；排在角色发放（3a-4）迁完之后。
命令号和错误码：proto.MODULES["level"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["level"]
SAVE_KEYS = ()


def register(router):
    pass
