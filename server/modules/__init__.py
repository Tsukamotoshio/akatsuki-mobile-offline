"""游戏模块。每个模块先写成单个文件 modules/<名>.py，提供 register(router)；长大了再拆成包。
模块之间不互相 import（check.py 检查），要通知别的模块就发事件（core/events.py），共用的规则放 services/。

客户端的每个 RPC 模块在这里都有一个文件，或者列在 NOT_PLANNED 里说明为什么不做（测试检查没有漏的）。
接一条命令 = 在那个模块的 register 里加一条路由；没有路由的请求只记一条日志。哪些命令有路由，运行 tools/jp_mobile/rpc_coverage.py 看。
"""
from . import (achievement, airship, arena, backpack, battle, beginner_carnival, challenge, chatroom, comeback, conquering, currency,
               dungeon, endless_tower, energy, equipment, event_dungeon, expedition, exploration, friend, gacha, general, guild,
               level, limited_reward, login, login_bonus, mail, mall, market, monster_book, notification,
               offline_reward, orbment, progressive_data, quest, raid, ranking, referee, role, role_shop, session,
               shop, star_plate, star_stone, status, training_event, trigger)

from ..save import SHARED_KEYS

ALL = (session, general, status, energy, currency, notification, monster_book, backpack, equipment, role, beginner_carnival,
       orbment, star_stone, star_plate, role_shop, level, mail, login_bonus, comeback, achievement, shop, gacha, mall,
       quest, trigger, exploration, event_dungeon, dungeon, battle, endless_tower, challenge,
       airship, expedition, training_event, arena, conquering,
       offline_reward, limited_reward, progressive_data, guild, market, friend, chatroom, referee, raid, ranking)

# 协议表里有上行命令、但不写新模块的
NOT_PLANNED = {
    "camping": "废案：野营在日服没有上线",
    "redeem": "兑换码是在线运营功能，不实现",
}


def register_all(router):
    for m in ALL:
        m.register(router)


def subscribe_all(events):
    """各模块订阅事件（模块里有 subscribe(events) 的才订）。"""
    for m in ALL:
        if hasattr(m, "subscribe"):
            m.subscribe(events)


def save_keys():
    """全部存档键：共用的和各模块自己的。"""
    return tuple(dict.fromkeys((*SHARED_KEYS, *(k for m in (*ALL, login) for k in getattr(m, "SAVE_KEYS", ())))))
