# -*- coding: utf-8 -*-
"""wa169 GM 实时给敌方挂异常状态（estatus）。"""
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
        self.state = {"deploy": [62112], "team_sub": []}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def count(c, code):
    return sum(1 for p in c.pushes if p[1] and p[1][0] == [code])


c = C()
B.run_auto_battle(c, {"roles": [100128, 100128, 100128],
                      "uids": ["e1", "e2", "e3"], "group": 1, "lv": 1,
                      "spds": [16.0] * 3, "hps": [1000.0] * 3,
                      "atk": 9301, "atk_list": [9301] * 3,
                      "hp_override": True})
efo = B.enemy_first_order(c)
# 3 只敌人，第三只已死
c.state["mob_hp"] = [1000.0, 1000.0, 0.0]
c.pushes.clear()

orders = B.gm_apply_enemy_status(c, 102, 99)
assert orders == [efo, efo + 1], orders
for o in orders:
    rec = [x for x in c.state["pstatus"][str(o)] if x["id"] == 102]
    assert rec and rec[0]["left"] == 99, rec
assert count(c, 513) == 2, count(c, 513)
print("E1 OK：estatus 102 99 → 2 只存活敌人，513×2，炎伤 99 回合")

c.pushes.clear()
orders = B.gm_apply_enemy_status(c, 120, 99, [2, 20])
assert orders == [efo, efo + 1], orders
for o in orders:
    rec = [x for x in c.state["pstatus"][str(o)] if x["id"] == 120]
    assert rec and rec[0]["params"][:3] == [99, 2, 20], rec
    _flat, _pct = B._attr_mods(c, o)
    assert _pct.get(7) == -20, (_flat, _pct)
print("E2 OK：estatus 120 99 2 20 → DEF -20% 99 回合，属性同步")

# 再挂一次同 id → 先 514 再 513（刷新，不叠加）
c.pushes.clear()
B.gm_apply_enemy_status(c, 120, 5, [2, 10])
for o in (efo, efo + 1):
    rec = [x for x in c.state["pstatus"][str(o)] if x["id"] == 120]
    assert len(rec) == 1 and rec[0]["left"] == 5, rec
assert count(c, 514) == 2 and count(c, 513) == 2, (
    count(c, 514), count(c, 513))
print("E3 OK：重复挂同 id → 514+513 刷新，账本不叠加")
print("ALL OK（gm estatus）")
