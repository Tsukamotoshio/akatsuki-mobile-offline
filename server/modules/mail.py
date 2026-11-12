"""邮件：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/08-后续实施手册.md 的 4a。
列表、未读数、领取、全部领取、删除、全部删除；附件走 services/rewards。
命令号和错误码：proto.MODULES["mail"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["mail"]
SAVE_KEYS = ()


def register(router):
    pass
