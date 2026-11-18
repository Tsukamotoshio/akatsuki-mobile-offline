"""训练活动：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 第 8 组（附录 B.3）。
手游里量最大的内容模块：主线探索地、素材探索地、期间限定活动都是它的关卡（4273 关）。
关卡自带 _weekday 和日期窗；带过期日期窗的活动关问 services/schedule.is_active("training_event", id)。
命令号和错误码：proto.MODULES["training_event"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["training_event"]
SAVE_KEYS = ()


def register(router):
    pass
