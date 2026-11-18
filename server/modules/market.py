"""市场（公会商店）：骨架，还没有路由。现状：没人答。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 9 组（附录 C.5、E.2）。
sync 272 / refresh 273 / buy 274。用公会贡献点换东西，定时换货；和公会一起做。
命令号和错误码：proto.MODULES["market"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["market"]
SAVE_KEYS = ()


def register(router):
    pass
