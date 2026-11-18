"""商城：骨架，还没有路由。现状：同步由桥代答空数据，购买没人答。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 4f。
sync 1 / buy 2 / record 3，命令号在 sint32 桶。全部「点一下直接获得」：BC 档位直接加 BC，充值道具直接给。
命令号和错误码：proto.MODULES["mall"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["mall"]
SAVE_KEYS = ()


def register(router):
    pass
