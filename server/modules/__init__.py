"""游戏模块。每个模块先写成单个文件 modules/<名>.py，提供 register(router)；长大了再拆成包。
模块之间不互相 import（check.py 检查），要通知别的模块就发事件（core/events.py），共用的规则放 services/。

客户端的每个 RPC 模块在这里都有一个文件，或者列在 NOT_PLANNED 里说明为什么不做（测试检查没有漏的）。
还没开始的模块是骨架：文件开头写了手册里的步骤和要点，register 还没有路由，请求仍由旧实现处理。
接管一条命令 = 在那个模块的 register 里加一条路由（有路由的请求就不再交给旧实现）；
哪些命令已经接管，运行 tools/jp_mobile/rpc_coverage.py 看。
"""
from . import (achievement, airship, arena, backpack, beginner_carnival, challenge, chatroom, conquering, currency,
               dungeon, endless_tower, energy, event_dungeon, expedition, exploration, friend, gacha, general, guild,
               level, limited_reward, login, login_bonus, mail, mall, market, monster_book, notification,
               offline_reward, orbment, progressive_data, quest, raid, ranking, referee, role, role_shop, session,
               shop, star_plate, star_stone, status, training_event, trigger)

ALL = (session, general, status, energy, currency, notification, monster_book, backpack, role, beginner_carnival,
       # 以下是骨架，按手册的步骤顺序
       orbment, star_stone, star_plate, role_shop, level, mail, login_bonus, achievement, shop, gacha, mall,
       quest, trigger, exploration, event_dungeon, dungeon, endless_tower, challenge,
       airship, expedition, training_event, arena, conquering,
       offline_reward, limited_reward, progressive_data, guild, market, friend, chatroom, referee, raid, ranking)

# 协议表里有上行命令、但不写新模块的
NOT_PLANNED = {
    "battle": "保留旧实现，只做收口和清理（手册第 9 节）",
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
    """新模块自己加的存档键（沿用旧实现的键已经在旧 SAVE_KEYS 里）。"""
    return [k for m in (*ALL, login) for k in getattr(m, "SAVE_KEYS", ())]
