# -*- coding: utf-8 -*-
"""编成自定义站位 → 战斗坐标（2026-10-17 用户实报"编成界面改变战斗站位无效"）。

266 Deploy 保存的布阵格 = 7 列（item=y*7+x）；layout 101 自由布阵区
rect(5,10,7x6) → 战场坐标 (5+gx, 10+gy)。没编成过回落 deploy_positions.json。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402


class FakeConn:
    def __init__(self, st=None):
        self.state = st if st is not None else {}


# ① 没编成过 → 回落外置固定表（allies[0]）
assert B._ally_battle_slots(FakeConn()) == []
f0 = B.deploy_slots("allies", B.DEFAULT_ALLY_SLOTS)[0]
assert B._ally_slot(FakeConn(), 0)[:2] == (f0[0], f0[1])

# ② 自定义 [3,1, 0,2, 5,3, 1,4] → (8,11) (5,12) (10,13) (6,14)
c = FakeConn({"deploy_slots": [3, 1, 0, 2, 5, 3, 1, 4]})
assert [p[:2] for p in B._ally_battle_slots(c)] == \
    [(8, 11), (5, 12), (10, 13), (6, 14)]
assert B._ally_slot(c, 2)[:2] == (10, 13)
# 超出对数的 order 回落外置表（表 4 条 → order4 = 表尾兜底 (8,8+i)=(8,12)）
# 2026-11-01：替补 / 超出的 order 放进部署区 rect(5,10,7x6) 的空格，
# 不再用旧兜底 (8,8+i)（会撞固定槽/敌方）。
_probe = B._ally_slot(c, 4)[:2]
assert 5 <= _probe[0] <= 11 and 10 <= _probe[1] <= 15, _probe
assert _probe not in [(8, 11), (5, 12), (10, 13), (6, 14)], _probe

# ③ 越界格截断：非法 (9,0) 丢弃，保留其前的 (1,1)→(6,11)
c2 = FakeConn({"deploy_slots": [1, 1, 9, 0]})
assert [p[:2] for p in B._ally_battle_slots(c2)] == [(6, 11)]

# ④ deployment_map 集成：我方 4 人用自定义坐标；敌方仍走外置表
_c = FakeConn({"deploy_slots": [3, 1, 0, 2, 5, 3, 1, 4]})
_m, _p, _e = B._battle_mobs, B.player_starter_roles, B.enemy_first_order
B._battle_mobs = lambda conn: {"roles": [100128]}
B.player_starter_roles = lambda conn=None: [201, 302, 62112, 1001]
B.enemy_first_order = lambda conn=None: 4
try:
    dm = B.deployment_map(_c)
finally:
    B._battle_mobs, B.player_starter_roles, B.enemy_first_order = _m, _p, _e
assert dm["0"]["position"] == {"x": 8, "y": 11}, dm["0"]
assert dm["3"]["position"] == {"x": 6, "y": 14}, dm["3"]
assert dm["4"]["position"] != dm["0"]["position"], dm["4"]

# ⑤ home / order 归位也走自定义
assert B._player_home_pos(_c) == (8, 11)
assert B._order_pos(_c, 2) == (10, 13)

print("ALL OK")
