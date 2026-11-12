"""成就：骨架，还没有路由。现状：旧实现处理（achv.py）。

步骤：本地 docs/mobile/08-后续实施手册.md 的 4c。
同时是新米訓練、フェスティバル、覚醒の道、关卡星数的底座（附录 F.2 的十种类型）。
模块只管存储、同步和领奖；计数靠各模块发事件，做到时在 core/events.py 登记。
每日 / 每周 / 每月重置：new_day 事件 + services/schedule.crossed_weekly_reset。
命令号和错误码：proto.MODULES["achievement"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["achievement"]
SAVE_KEYS = ()


def register(router):
    pass
