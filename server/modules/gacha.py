"""扭蛋：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/08-后续实施手册.md 的 4e-1 – 4e-4。
有效池 = 常驻 + 已解锁的故事池 + services/schedule.is_active("gacha_limited", id) 选中的限定池。
抽取：先按 gacha_box 的各星比例定稀有度，再按 gacha._roleRatio 的权重选人（手册附录 J）。
命令号和错误码：proto.MODULES["gacha"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["gacha"]
SAVE_KEYS = ()


def register(router):
    pass
