"""导力器：骨架，还没有路由。现状：旧实现处理；登录时的 512 重发由角色模块经桥调旧实现。

步骤：本地 docs/mobile/08-后续实施手册.md 的 2f。
同步 256 → 512，插 / 拔石英 272 / 273，石英升级 274，开槽 288 / 强化槽 289；按角色实例 uid 存。
命令号和错误码：proto.MODULES["orbment"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["orbment"]
SAVE_KEYS = ()


def register(router):
    pass
