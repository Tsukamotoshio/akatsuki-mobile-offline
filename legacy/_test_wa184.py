# -*- coding: utf-8 -*-
"""wa184：未解析被动的事件型实装回归。

C1 1081 HurtConvertToHp 是**被击侧**吸收（12274 受伤 100 → 回 10）
C2 event23 被动盾 770 物理无效（1202151，4 次）
C3 770 不挡魔法；魔法仍照常扣血
C4 event23 被动盾 768 全元素（13933 的 params[1]=20059）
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
        self.addr = "wa184"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def setup(rid, sid):
    c = C({"deploy": [rid], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["wa184"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [10000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True, "enemy_cp": 0,
    })
    c.state["passive_fx"] = {"roles": {}, "auras": []}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    orig = B._passive_skill_ids
    B._passive_skill_ids = lambda conn, r: [int(sid)]
    try:
        B.passive_inject(c)
    finally:
        B._passive_skill_ids = orig
    # passive_inject 会按角色基础属性重算 HP；测试固定血量要放在它之后。
    c.state["role_hp"] = [1000]
    c.state["role_hp_max"] = [2000]
    return c


# C1：1081 被击侧吸收 10%
c = setup(1805, 12274)
fx = B._fx_role(c, 0) or {}
# wa244：12274 是「味方全体」Passive → 非属性效果改记 aura（队友也吃）。
# 有效值 = 个人 fx + 队伍光环。
_pt = B._fx_party_at(c, 0)
assert int(fx.get("hurt_convert") or 0) + int(
    _pt.get("hurt_convert") or 0) == 10, (fx, _pt)
assert int(fx.get("lifesteal") or 0) == 0, fx
d, procd = B._apply_player_damage(c, 0, 100, magic=False,
                                  reacquire=False)
assert d == 100, d
assert c.state["role_hp"][0] == 910, c.state["role_hp"]
print("C1 12274 受伤 100 → HP 910（吸收 10%）OK")

# C2：770 物理无效 4 次
c = setup(302, 1202151)
fx = B._fx_role(c, 0) or {}
assert any(int(s.get("case") or 0) == 770 for s in fx.get("shields") or []), fx
for i in range(4):
    d, _ = B._apply_player_damage(c, 0, 100, magic=False,
                                  reacquire=False)
    assert d == 0, (i, d)
assert c.state["role_hp"][0] == 1000, c.state["role_hp"]
print("C2 1202151 物理盾 4 次全部挡下 OK")

# C3：同一盾不挡魔法
d, _ = B._apply_player_damage(c, 0, 100, magic=True, reacquire=False)
assert d == 100, d
assert c.state["role_hp"][0] == 900, c.state["role_hp"]
print("C3 770 不挡魔法（HP 900）OK")

# C4：768 全元素（params[1]=20059）
c = setup(1805, 132871)
fx = B._fx_role(c, 0) or {}
assert any(int(s.get("case") or 0) == 768
           and int(s.get("element") or 0) == 20059
           for s in fx.get("shields") or []), fx
d, _ = B._apply_player_damage(c, 0, 100, magic=False, reacquire=False)
assert d == 0, d
assert c.state["role_hp"][0] == 1000, c.state["role_hp"]
print("C4 132871 全元素盾挡下物理伤害 OK")

print("ALL OK（wa184）")
