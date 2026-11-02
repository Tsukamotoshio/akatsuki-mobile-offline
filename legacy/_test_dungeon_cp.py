# -*- coding: utf-8 -*-
"""2026-11-01 用户第 2 条：探索地内 CP 跨战斗继承。

P1 同副本战斗结束 -> dungeon_cp 按实例 uid 记账
P2 下一场开战 -> 按实例 uid 恢复到新 Order 账本（换位也跟随角色）
P3 离本/新副本 -> dungeon_cp 清空（回默认 25）
P4 城镇战斗不记账
P5 本体 + 同角色助っ人（媞妲实机）：各自 CP 不互相覆盖
P6 下一场：本体恢复自己的 CP，助っ人恢复助っ人的 CP
P7 旧存档（role id 键）兼容：本体按旧键兜底，助っ人不受污染
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402
import dungeon as D  # noqa: E402


class FakeConn:
    def __init__(self, st=None):
        self.state = st if st is not None else {}
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


_efo = B.enemy_first_order
B.enemy_first_order = lambda conn=None: 4
try:
    # P1
    c = FakeConn({"dungeon_instance": 5001,
                  "battle_order_roles": [201, 302, 62112, 1001],
                  "cp": {0: 50, 1: 70, 2: 25, 3: 0}})
    B.remember_dungeon_cp(c)
    assert c.state["dungeon_cp"] == {"role-local-201": 50,
                                     "role-local-302": 70,
                                     "role-local-62112": 25,
                                     "role-local-1001": 0}, \
        c.state.get("dungeon_cp")
    print("P1 OK：战斗结束按实例 uid 记账", c.state["dungeon_cp"])

    # P2：换层/下一场，Order 顺序变化也按实例恢复
    c2 = FakeConn({"dungeon_instance": 5001,
                   "dungeon_cp": c.state["dungeon_cp"],
                   "battle_order_roles": [302, 201, 1001, 62112],
                   "cp": {}})
    B._restore_dungeon_cp(c2)
    assert c2.state["cp"] == {0: 70, 1: 50, 2: 0, 3: 25}, c2.state["cp"]
    print("P2 OK：下一场按实例恢复 CP", c2.state["cp"])

    # P3：离本清账（新探索地回 25）
    c3 = FakeConn({"dungeon_instance": 5001, "dungeon_cp": {"role-local-201": 50},
                   "dungeon_floor_idx": 0, "in_dungeon": True})
    D.push_exit(c3)
    assert "dungeon_cp" not in c3.state, c3.state.get("dungeon_cp")
    print("P3 OK：离本清空 dungeon_cp（新探索地回默认 25）")

    # P4：城镇战斗不记账
    c4 = FakeConn({"battle_order_roles": [201, 302],
                   "cp": {0: 50, 1: 70}})
    B.remember_dungeon_cp(c4)
    assert "dungeon_cp" not in c4.state, c4.state.get("dungeon_cp")
    print("P4 OK：城镇战斗不保存 CP")
finally:
    B.enemy_first_order = _efo


# ---- P5/P6：同角色本体 + 助っ人（2026-11-01 媞妲实机）----
_TITA_STATE = {
    "dungeon_instance": 5001,
    "helper_rid": 1605,
    "deploy": [1307, 806, 1605, 1106],
    "deploy_uids": ["role-local-1305", "role-local-805",
                    "role-local-1605#684", "role-local-1106"],
    "role_dupes": {"1605": ["role-local-1605#684"]},
    "team_sub": [2306, 64906, 61406],
    "battle_order_roles": [1307, 806, 1605, 1106,
                           2306, 64906, 61406, 1605],
}

_efo2 = B.enemy_first_order
B.enemy_first_order = lambda conn=None: 8
try:
    c5 = FakeConn(dict(_TITA_STATE))
    c5.state["cp"] = {0: 80, 1: 70, 2: 40, 3: 50,
                      4: 25, 5: 25, 6: 25, 7: 25}
    B.remember_dungeon_cp(c5)
    _book = c5.state["dungeon_cp"]
    assert _book.get("role-local-1605#684") == 40, _book
    assert _book.get("helper:1605") == 25, _book
    print("P5 OK：本体/助っ人同 role 各自记账", _book)

    c6 = FakeConn(dict(_TITA_STATE))
    c6.state["dungeon_cp"] = _book
    c6.state["cp"] = {i: 25 for i in range(8)}
    B._restore_dungeon_cp(c6)
    assert c6.state["cp"][2] == 40, c6.state["cp"]
    assert c6.state["cp"][7] == 25, c6.state["cp"]
    print("P6 OK：本体恢复 40 / 助っ人保持 25", c6.state["cp"])

    # P7：旧存档按 role id 键（"1605"）——本体兜底，助っ人不吃旧键
    c7 = FakeConn(dict(_TITA_STATE))
    c7.state["dungeon_cp"] = {"1605": 40, "1307": 55}
    c7.state["cp"] = {i: 25 for i in range(8)}
    B._restore_dungeon_cp(c7)
    assert c7.state["cp"][2] == 40, c7.state["cp"]
    assert c7.state["cp"][7] == 25, c7.state["cp"]
    print("P7 OK：旧 role id 键兼容，助っ人不被污染", c7.state["cp"])
finally:
    B.enemy_first_order = _efo2

# ---- P8：断线续玩快照（无 cp_keys 的旧格式）同 rid 也不覆盖 ----
import resume_state as RS  # noqa: E402
_rs = {"in_dungeon": True, "instance": 5001, "section": 5001,
       "cp": {"0": 80, "2": 40, "7": 25},
       "battle_order_roles": [1307, 806, 1605, 1106,
                              2306, 64906, 61406, 1605]}
c8 = FakeConn({})
RS._restore_runtime(c8, _rs)
assert c8.state["dungeon_cp"].get("1605") == 40, c8.state["dungeon_cp"]
assert c8.state["dungeon_cp"].get("helper:1605") == 25, \
    c8.state["dungeon_cp"]
print("P8 OK：旧续玩快照同 rid 不再互相覆盖", c8.state["dungeon_cp"])

print("ALL OK")
