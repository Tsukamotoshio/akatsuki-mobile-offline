# -*- coding: utf-8 -*-
"""D1-D5：我方/敌方开局站位重叠（2026-10-31 用户第 3 条）。

根因：默认表我方第 2 槽 (8,7) 与敌方第 5 槽 (8,7) 完全同格，
6 只以上敌人的战斗（训练/大乱斗等）开局就叠在一起；敌人超过 8 只时
兜底 (7,4+k) 还会撞到我方 (7,8)。
修法（2026-11-01 更新）：保留原版/自定义我方槽位，改由
battle._safe_enemy_slots 把与**我方格子/部署区**冲突的敌人挪到外置表
其它空槽（或最近空格）。用户实报"红圈里生成一只怪"就是敌人占了我方
固定槽 (8,7)；旧版挪我方会留下敌人站在玩家圈里。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402


class FakeConn:
    def __init__(self, st=None):
        self.state = st if st is not None else {}


def _mobs(n):
    return {"roles": [100101 + i for i in range(n)], "hps": [100] * n}


# D1 6 只敌人：我方固定第 2 槽保持 (8,7)，敌人第 5 槽改去别处
c6 = FakeConn({"battle_mobs": _mobs(6)})
enemy6 = B._enemy_deploy_cells(c6)
assert (8, 7) not in enemy6, enemy6
ally1 = B._ally_slot(c6, 1)[:2]
assert ally1 == (8, 7), ally1          # 原版固定槽不再因敌人挪动
assert ally1 not in enemy6, (ally1, enemy6)
print("D1 OK：6 敌时敌人从 (8,7) 挪走，我方固定槽 (8,7) 保持")

# D2 3 只敌人：敌方第 5 槽没人站，我方保持原表 (8,7)
c3 = FakeConn({"battle_mobs": _mobs(3)})
enemy3 = B._enemy_deploy_cells(c3)
assert (8, 7) not in enemy3, enemy3
assert B._ally_slot(c3, 1)[:2] == (8, 7), B._ally_slot(c3, 1)
print("D2 OK：3 敌时不挪动我方（保持原版固定槽）")

# D3 敌人自定义站位撞到我方第 1 槽 (8,10) -> 挪敌人，不挪我方
cpos = FakeConn({"battle_mobs": {"roles": [100101], "hps": [100],
                                 "positions": [[8, 10]]}})
assert B._ally_slot(cpos, 0)[:2] == (8, 10), B._ally_slot(cpos, 0)
assert (8, 10) not in B._enemy_deploy_cells(cpos), B._enemy_deploy_cells(cpos)
print("D3 OK：敌方自定义站位 (8,10) 被挪走，我方保持 (8,10)")

# D4 deployment_map 集成：6 敌 + 我方 4 人，所有我方坐标与敌方不重合
c = FakeConn({"battle_mobs": _mobs(6)})
_p, _e = B.player_starter_roles, B.enemy_first_order
B.player_starter_roles = lambda conn=None: [201, 302, 62112, 1001]
B.enemy_first_order = lambda conn=None: 4
try:
    dm = B.deployment_map(c)
finally:
    B.player_starter_roles, B.enemy_first_order = _p, _e
ally_cells = {tuple(dm[str(i)]["position"].values()) for i in range(4)}
enemy_cells = {tuple(dm[str(4 + k)]["position"].values()) for k in range(6)}
assert not (ally_cells & enemy_cells), (ally_cells, enemy_cells)
assert len(ally_cells) == 4, ally_cells
print("D4 OK：deployment_map 4 我方 vs 6 敌方 = 0 重合")

# D5 自定义编成（y>=10）本身不重叠：不额外挪动
cc = FakeConn({"battle_mobs": _mobs(6),
               "deploy_slots": [3, 1, 0, 2, 5, 3, 1, 4]})
assert B._ally_slot(cc, 0)[:2] == (8, 11)
assert B._ally_slot(cc, 3)[:2] == (6, 14)
print("D5 OK：自定义编成站位保持不动")

# D6 先发 4 + 替补 4（客户端 TeamRoles 共 8）：8 个我方格子唯一，
#    且敌方不落在部署区 red circle 内、也不与我方同格。
c8 = FakeConn({"battle_mobs": _mobs(6)})
_ps, _br, _efo2 = B.player_starter_roles, B.bench_roles, B.enemy_first_order
B.player_starter_roles = lambda conn=None: [201, 302, 6003, 6005]
B.bench_roles = lambda conn=None: [2405, 4505, 1605, 6605]
B.enemy_first_order = lambda conn=None: 8
try:
    dm8 = B.deployment_map(c8)
finally:
    B.player_starter_roles, B.bench_roles, B.enemy_first_order = _ps, _br, _efo2
pc = [(dm8[str(i)]["position"]["x"], dm8[str(i)]["position"]["y"])
      for i in range(8)]
ec = [(dm8[str(8 + k)]["position"]["x"], dm8[str(8 + k)]["position"]["y"])
      for k in range(6)]
assert len(set(pc)) == 8, pc
assert not (set(pc) & set(ec)), (pc, ec)
assert not any(5 <= x <= 11 and 10 <= y <= 15 for x, y in ec), ec
print("D6 OK：8 人队/6 敌，敌方不进部署区且无重合")

print("ALL OK")
