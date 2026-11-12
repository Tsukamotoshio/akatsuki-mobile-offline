"""商店：骨架，还没有路由。现状：旧实现处理。

步骤：本地 docs/mobile/08-后续实施手册.md 的 4d-1、4d-2。
开店 256、买 257、卖 258、卖耀晶 259、合成石英 260；快捷购买 261、买 AP 262、用 AP 药 263、买 AP 次数 264。
充值货币标价的免费（付费功能规则）；资源和动作同成同败。
命令号和错误码：proto.MODULES["shop"]（从客户端枚举生成）。
"""
from ..proto import MODULES

M = MODULES["shop"]
SAVE_KEYS = ()


def register(router):
    pass
