"""游戏模块。每个模块先写成单个文件 modules/<名>.py，提供 register(router)；长大了再拆成包。
模块之间不互相 import（check.py 检查）。"""
from . import backpack, beginner_carnival, currency, energy, general, login, monster_book, notification, role, session, status

ALL = (session, general, status, energy, currency, notification, monster_book, backpack, role, beginner_carnival)


def register_all(router):
    for m in ALL:
        m.register(router)


def save_keys():
    """新模块自己加的存档键（沿用旧实现的键已经在旧 SAVE_KEYS 里）。"""
    return [k for m in (*ALL, login) for k in getattr(m, "SAVE_KEYS", ())]
