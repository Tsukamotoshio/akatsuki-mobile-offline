"""游戏模块。每个模块先写成单个文件 modules/<名>.py，提供 register(router)；长大了再拆成包。
模块之间不互相 import（check.py 检查）。"""
from . import currency, energy, monster_book, notification, session, status

ALL = (session, status, energy, currency, notification, monster_book)


def register_all(router):
    for m in ALL:
        m.register(router)
