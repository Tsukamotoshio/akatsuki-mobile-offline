# -*- coding: utf-8 -*-
"""PR #23 复审：月曜 3x3 BOSS 随机移动落点不出界、不叠人、不超 MOV。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class C:
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = C()
_orig = {
    "_enemy_pos": B._enemy_pos,
    "_deploy_size_class": B._deploy_size_class,
    "_hit_attr": B._hit_attr,
    "_alive_player_orders": B._alive_player_orders,
    "_mob_hp_ledger": B._mob_hp_ledger,
    "enemy_orders": B.enemy_orders,
    "_order_battle_pos": B._order_battle_pos,
    "enemy_first_order": B.enemy_first_order,
}
try:
    B._enemy_pos = lambda conn, order: (15, 15)
    B._deploy_size_class = lambda conn, order: 1
    B._hit_attr = lambda conn, order, attr: 5
    B._alive_player_orders = lambda conn: [0]
    B._mob_hp_ledger = lambda conn: [100.0]
    B.enemy_orders = lambda conn: [1]
    B._order_battle_pos = lambda conn, order: (10, 10)
    B.enemy_first_order = lambda conn: 1
    for _ in range(100):
        x, y = B._monday_boss_move_dest(c, 1)
        assert 1 <= x <= 15 and 1 <= y <= 15, (x, y)
        # 3x3 脚印不能覆盖玩家 (10,10)
        assert not (abs(x - 10) <= 1 and abs(y - 10) <= 1), (x, y)
        # 切比雪夫距离不超过 MOV=5
        assert max(abs(x - 15), abs(y - 15)) <= 5, (x, y)
finally:
    for k, v in _orig.items():
        setattr(B, k, v)

print("OK：月曜 BOSS 移动 100 次全部在 1..15、避开玩家、MOV<=5")
print("ALL OK")
