"""推荐人：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 9 组（附录 B.7）。
多人功能：保持空同步，打开面板不崩即可。命令号在 sint32 桶。
命令号和错误码：proto.MODULES["referee"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["referee"]
SAVE_KEYS = ()


def register(router):
    pass
