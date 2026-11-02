# -*- coding: utf-8 -*-
"""③⁸⁹ MOV（移动力）实装：属性同步 / Command aura / 服务器兜底校验。

M1 type3 味方全体 MOV+1（122368）→ 全队 _attr_mods flat[11]=+1，224 推送
M2 type4 Command MOV+1（1202171）→ 持有者账本、友军 aura、224 面板
M3 on_player_move：MOV 范围内接受；超出 MOV（切比雪夫距离）原地不动
M4 审计口径：case526 不再标「部分」
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import passive_audit as PA  # noqa: E402
import quests as Q  # noqa: E402
import role_attrs as RA  # noqa: E402

Q.persist = lambda conn: None

orig_sids = B._passive_skill_ids


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "mov-test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _ids(mapping):
    B._passive_skill_ids = lambda conn, rid: list(
        mapping.get(int(rid), []))


def _make(deploy, enemies=2):
    c = C({"deploy": list(deploy), "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["seed"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [10000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True, "enemy_cp": 0})
    c.state["battle_mobs"] = {
        "roles": [100128] * enemies,
        "uids": ["enemy-%d" % (i + 1) for i in range(enemies)],
        "group": 1, "lv": 1, "spds": [16.0] * enemies,
        "hps": [10000000.0] * enemies}
    c.state["mob_hp"] = [10000000.0] * enemies
    c.state["mob_hp_max"] = [10000000.0] * enemies
    c.state["role_hp"] = [1000] * len(deploy)
    c.state["role_hp_max"] = [1000] * len(deploy)
    c.state["role_hp_base_max"] = [1000] * len(deploy)
    c.state["guild_bonus"] = {}
    c.state["in_battle"] = True
    c.state["battle_start_attr_done"] = True
    c.state["pstatus"] = {}
    c.state["player_pos_by_order"] = {}
    return c


def _attr224(c, order, attr):
    vals = []
    for mod, u, s, _x in c.pushes:
        if mod != B.R.C_BATTLE or not u or not s:
            continue
        if u[0] != [224] or len(s[0]) < 3:
            continue
        if int(s[0][0]) == int(order) and int(s[0][1]) == int(attr):
            vals.append(int(s[0][2]))
    return vals


try:
    # ---- M1：type3 味方全体 MOV+1 --------------------------------------
    _ids({201: [122368], 202: []})
    c = _make([201, 202])
    B.passive_inject(c)
    for o in (0, 1):
        flat, _p = B._attr_mods(c, o)
        assert int(flat.get(11) or 0) == 1, (o, flat)
        assert _attr224(c, o, 11), (o, "224 attr11 未推送")
    print("M1 OK：味方全体 MOV+1 → 全队账本 +1，224 已推送")

    # ---- M2：type4 Command MOV+1 --------------------------------------
    _ids({201: [1202171], 202: []})
    c = _make([201, 202])
    B.passive_inject(c)
    _f0, _p0 = B._attr_mods(c, 0)
    assert int(_f0.get(11) or 0) == 1, _f0          # 持有者：状态账本
    _f1, _p1 = B._attr_mods(c, 1)
    assert int(_f1.get(11) or 0) == 0, _f1          # 非持有者：aura
    pt1 = B._fx_party_at(c, 1)
    assert int((pt1.get("attr_flat") or {}).get(11) or 0) == 1, pt1
    for o in (0, 1):
        assert _attr224(c, o, 11), (o, "224 attr11 未推送")
    print("M2 OK：Command MOV+1 → 持有者账本 / 友军 aura / 224 面板")

    # ---- M3：玩家移动兜底校验 ------------------------------------------
    _ids({})
    c = _make([201, 202])
    B.passive_inject(c)
    c.state["player_pos_by_order"]["0"] = (5, 5)
    mov = int(B._player_combat_attr(c, 0, 11))
    if mov <= 0:
        mov = int((c.state.get("attr_display") or {}).get("0", {}).get(11) or 0)
    assert mov > 0, "Order0 的 MOV 读不到"

    def _last_move():
        for mod, u, _s, st in reversed(c.pushes):
            if mod == B.R.C_BATTLE and u and u[0] == [206]:
                return json.loads(st[0][0])
        return None

    c.pushes = []
    assert B.on_player_move(c, [1, 5 + mov, 5]) is True
    pos = _last_move()
    assert pos == {"x": 5 + mov, "y": 5}, pos
    # 超出 MOV → 原地（服务器不接受脏包）
    c.state["player_pos_by_order"]["0"] = (5, 5)
    c.pushes = []
    assert B.on_player_move(c, [1, 5 + mov + 3, 5]) is True
    pos = _last_move()
    assert pos == {"x": 5, "y": 5}, pos
    print("M3 OK：MOV=%d 内接受；超出 MOV 原地" % mov)

    # ---- M4：审计口径 ---------------------------------------------------
    st, _h, _n = PA.classify_status(11418, 526, [0, 1, 1])
    assert st == PA.IMPL, (st, _n)
    print("M4 OK：case526 MOV 审计=已实现")
finally:
    B._passive_skill_ids = orig_sids

print("ALL OK（mov）")
