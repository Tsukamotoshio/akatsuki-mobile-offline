# -*- coding: utf-8 -*-
"""③⁹⁰ 击退/牵引目的地按部署尺寸收缩边界（百烈撃卡死修复）。

K1 role_sizes.json：world boss 990304 / 100128 = 3x3，800672 = 1x1
K2 3x3 目标推到 x=15 时不再越界到 16（中心 ±1 必须留在 0..16）
K3 1x1 目标仍可到 16（原行为不变）
K4 3x3 纵向同理（y 边界）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "kb-test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _make(role):
    c = C({"deploy": [201, 202], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [role], "uids": ["seed"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [10000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True, "enemy_cp": 0})
    c.state["battle_mobs"] = {
        "roles": [role, role], "uids": ["e1", "e2"],
        "group": 1, "lv": 1, "spds": [16.0, 16.0],
        "hps": [10000000.0, 10000000.0]}
    c.state["mob_hp"] = [10000000.0, 10000000.0]
    c.state["mob_hp_max"] = [10000000.0, 10000000.0]
    c.state["role_hp"] = [1000, 1000]
    c.state["role_hp_max"] = [1000, 1000]
    c.state["role_hp_base_max"] = [1000, 1000]
    c.state["guild_bonus"] = {}
    c.state["in_battle"] = True
    c.state["battle_start_attr_done"] = True
    c.state["pstatus"] = {}
    c.state["player_pos_by_order"] = {"0": (10, 12)}
    efo = B.enemy_first_order(c)
    c.state["enemy_pos"] = {str(efo): (15, 12)}
    return c, efo


try:
    # ---- K1：尺寸表 ----------------------------------------------------
    sizes = B._role_sizes()
    assert int(sizes.get(990304, -1)) == 1, sizes.get(990304)
    assert int(sizes.get(100128, -1)) == 1, sizes.get(100128)
    assert int(sizes.get(800672, -1)) == 0, sizes.get(800672)
    print("K1 OK：role_sizes 990304/100128=3x3，800672=1x1")

    # ---- K2：3x3 横向边界 ----------------------------------------------
    c, efo = _make(990304)
    assert B._deploy_size_class(c, efo) == 1
    nxt = B._kb_destination(c, 0, efo, 5, 4)
    assert nxt == (15, 12), nxt
    print("K2 OK：3x3 目标推到 (15,12) 停住（不再越界到 16）")

    # ---- K3：1x1 横向边界（原行为） ------------------------------------
    c, efo = _make(800672)
    assert B._deploy_size_class(c, efo) == 0
    nxt = B._kb_destination(c, 0, efo, 5, 4)
    assert nxt == (16, 12), nxt
    print("K3 OK：1x1 目标仍可到 (16,12)")

    # ---- K4：3x3 纵向边界 ----------------------------------------------
    c, efo = _make(990304)
    c.state["player_pos_by_order"] = {"0": (12, 10)}
    c.state["enemy_pos"] = {str(efo): (12, 15)}
    nxt = B._kb_destination(c, 0, efo, 5, 4)
    assert nxt == (12, 15), nxt
    print("K4 OK：3x3 目标推到 (12,15) 停住")

    # ---- K5：3x3 施法者拉 1x1 目标，不能拉进施法者脚印 ----------------
    # 目标 Order0（1x1）在 (10,12)，3x3 敌人 Order4 在 (15,12)；
    # 拉近时中心距离应停在 2（足迹贴住），旧实现停在 1（落进 3x3 里）。
    c, efo = _make(990304)
    c.state["player_pos_by_order"] = {"0": (10, 12)}
    c.state["enemy_pos"] = {str(efo): (15, 12)}
    nxt = B._kb_destination(c, efo, 0, -10, 5)
    assert nxt == (13, 12), nxt
    print("K5 OK：3x3 施法者拉 1x1 目标停在 (13,12)（中心距离 2）")
finally:
    pass

print("ALL OK（kb bounds）")
