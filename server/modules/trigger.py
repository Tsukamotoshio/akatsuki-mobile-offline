"""触发器：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 5b。
Trigger 256、TutorialSkipTriggers 257。条件（_c<组>…）和动作（_a<组>…）各写成「组名 → 函数」的注册表，
表现类动作客户端自己做，服务器只做状态类。
命令号和错误码：proto.MODULES["trigger"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["trigger"]
SAVE_KEYS = ()


def register(router):
    pass
