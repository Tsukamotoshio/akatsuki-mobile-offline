"""角色商店（指名召集）：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/08-后续实施手册.md 的 3g。
兑换 272（role_shop 表：道具换角色，同成同败）、有效 id 273 → 529；限时的行问 services/schedule。
命令号和错误码：proto.MODULES["role_shop"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["role_shop"]
SAVE_KEYS = ()


def register(router):
    pass
