# -*- coding: utf-8 -*-
"""wa251：魔獣図鑑 watch/meet 键改 role id（情报卡 ???）/ 世界BOSS AT即死耐性。

2026-10-25 用户第 1/2 条：
  1. 解析过属性了，用观察面板打开还是看不见（属性有効率/状態変化有効率 ???）；
  2. 世界BOSS 的即死耐性有问题，前面测试有两次 BOSS 被即死死掉。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import battlestats as BS    # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa251"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob=100113, hp=5000):
    c = FakeConn({})
    c.state["deploy"] = [401, 402, 403, 404]
    c.state["team_sub"] = [405, 406]
    c.state["battle_order_roles"] = [401, 402, 403, 404, 405, 406]
    c.state["battle_order_swap"] = {}
    c.state["battle_mobs"] = {
        "roles": [mob], "uids": ["e0"], "group": 1, "lv": 1,
        "spds": [10.0], "hps": [hp], "atk": 9001, "atk_list": [9001],
    }
    c.state["role_hp"] = [1000] * 6
    c.state["role_hp_initial"] = [1000] * 6
    c.state["role_hp_max"] = [1000] * 6
    c.state["mob_hp"] = [hp]
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = [110]      # 即死（case 11）
    c.state["atb"] = [[o, 10.0, (o + 1) * 10, o] for o in range(4)] + \
        [[4, 10.0, 40, 4], [5, 10.0, 50, 5], [6, 10.0, 60, 6]]
    c.state["player_pos_by_order"] = {str(o): (8, 8 + o) for o in range(4)}
    c.state["player_pos"] = (8, 8)
    c.state["role_ep"] = {o: 500 for o in range(6)}
    c.state["cp"] = {0: 100}
    c.state["in_battle"] = True
    c.pushes.clear()
    return c


# ---- M1 情報分析 watch_role：推 515 [role id]，世界BOSS 也登记 ----
c = make_conn()
BS.watch_role(c, 990300)
assert (c.state.get("monster_book") or {}).get("watch", {}).get("990300") is True, \
    c.state.get("monster_book")
p515 = [p for p in c.pushes if p[1] and p[1][0] and p[1][0][0] == 515]
assert p515 and p515[-1][1][1] == [990300], p515
c.pushes.clear()
BS.watch_role(c, 990300)          # 重复分析不重复推
assert not any(p[1] and p[1][0] and p[1][0][0] == 515 for p in c.pushes)
print("M1 OK：watch_role 推 WatchChanged[990300]（role id），重复不推")

# ---- M2 遭遇 MeetChanged 也用 role id（100113 而不是 55008）----
c = make_conn()
BS.battle_start(c)
meet = (c.state.get("monster_book") or {}).get("meet") or {}
assert meet.get("100113") == 1, meet
p514 = [p for p in c.pushes if p[1] and p[1][0] and p[1][0][0] == 514]
assert p514 and p514[-1][1][1] == [100113, 1], p514
print("M2 OK：battle_start 推 MeetChanged[100113,1]（role id）")

# ---- M3 旧存档迁移：55008→100113，50002→100101，计数保留 ----
c = FakeConn({"monster_book": {
    "meet": {"55008": 3, "50002": 2},
    "watch": {"55008": True, "50002": True, "990300": True},
}})
n = BS.migrate_book_ids(c)
mb = c.state["monster_book"]
assert n == 4, n
assert mb["meet"] == {"100113": 3, "100101": 2}, mb
assert mb["watch"] == {"100113": True, "100101": True, "990300": True}, mb
print("M3 OK：図鑑键迁移 55008→100113 / 50002→100101（保留计数）")

# ---- M4 世界BOSS：AT 即死被即死耐性挡住，只吃普通伤害 ----
c = make_conn(mob=990300, hp=1000000)
efo = B.enemy_first_order(c)
_orig_dmg = B.player_damage
B.player_damage = lambda *a, **kw: (100, False, 0)
try:
    assert B.on_player_attack(
        c, [json.dumps([1]), json.dumps([efo + 1]),
            json.dumps(8012), json.dumps({"x": 8, "y": 8})])
finally:
    B.player_damage = _orig_dmg
assert c.state["mob_hp"][0] == 1000000 - 100, c.state["mob_hp"]
assert c.state["mob_hp"][0] > 0
assert not B._enemy_pstatus_has(c, efo, 141), c.state.get("pstatus")
print("M4 OK：990300 AT即死被抵抗 → HP 1000000→%s（只吃普通伤害）"
      % c.state["mob_hp"][0])

# ---- M5 普通杂鱼（部分有効率 30%）AT 即死照常秒杀（只有完全免疫才挡）----
c = make_conn(mob=100113, hp=5000)
efo = B.enemy_first_order(c)
assert B._status_resist_chance(c, efo, 141, 1056) == 70.0   # 30% 有効
_orig_dmg = B.player_damage
B.player_damage = lambda *a, **kw: (100, False, 0)
try:
    assert B.on_player_attack(
        c, [json.dumps([1]), json.dumps([efo + 1]),
            json.dumps(8012), json.dumps({"x": 8, "y": 8})])
finally:
    B.player_damage = _orig_dmg
assert c.state["mob_hp"][0] == 0, c.state["mob_hp"]
print("M5 OK：普通杂鱼 AT即死 照常秒杀（HP→0）")

# ---- M6 世界BOSS 即死有効率 = 0（抵抗 100%）----
c = make_conn(mob=990300)
efo = B.enemy_first_order(c)
assert B._status_resist_chance(c, efo, 141, 1056) == 100.0
assert B._status_resist_chance(c, efo, 200001, 1056) == 100.0
print("M6 OK：990300 即死有効率0 → 抵抗率100%")

print("ALL OK（wa251）")
