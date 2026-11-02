# -*- coding: utf-8 -*-
"""③⁸⁸ 味方全体/敵全体 作用域 + 同款 status 跨角色叠加。

A1 type3 味方全体（12204 STR+4 状态8001）→ 两名友军都有数值
A2 两名角色同款 status（12204 4% + 120512 10%）→ 叠加 14%，图标一份
A3 同一角色多等级（12204 4% + 12227 15%）→ 取较大 15%
A4 type4 Command（12285 STR+3 状态8102）→ 持有者账本、友军 aura + 图标
A5 Command 持有者战斗不能 → 友军 aura 图标撤掉、数值回落
A6 敵全体被动（142531 マッドネススマイル）→ 每只敌人都挂 + 图标
A7 Command 断気（敌全体）→ 每只敌人都获得 + 图标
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

orig_sids = B._passive_skill_ids
orig_append = B._status_append


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "scope-all"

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
    # setup 的 auto battle 已给 seed 敌人挂过被动；换敌人后清空，
    # 保证第二次 passive_inject 对每只敌人都重新挂。
    c.state["pstatus"] = {}
    return c


def _record():
    calls = []

    def _f(conn, uid, sid, params):
        calls.append((str(uid), int(sid)))
        return orig_append(conn, uid, sid, params)
    B._status_append = _f
    return calls


try:
    # ---- A1：type3 味方全体 --------------------------------------------
    _ids({201: [12204], 202: []})
    c = _make([201, 202])
    B.passive_inject(c)
    for o in (0, 1):
        uid = B._unit_uid(c, o)
        p = (c.state.get("passive_status_params") or {}).get((uid, 8001))
        assert p and int(p[2]) == 4, (o, p)
        _f, pct = B._attr_mods(c, o)
        assert int(pct.get(6) or 0) == 4, (o, pct)
        assert int(pct.get(7) or 0) == 15, (o, pct)   # 8002 DEF+15
    print("A1 OK：味方全体 STR+4/DEF+15 对两名友军都生效")

    # ---- A2：不同角色同款 status 叠加，图标一份 -------------------------
    _ids({201: [12204], 202: [120512]})   # 4% + 10%，同一 status 8001
    c = _make([201, 202])
    B.passive_inject(c)
    for o in (0, 1):
        uid = B._unit_uid(c, o)
        p = (c.state.get("passive_status_params") or {}).get((uid, 8001))
        assert p and int(p[2]) == 14, (o, p)
        _f, pct = B._attr_mods(c, o)
        assert int(pct.get(6) or 0) == 14, (o, pct)
        n = (c.state.get("passive_status") or []).count((uid, 8001))
        assert n == 1, (o, n, c.state.get("passive_status"))
    print("A2 OK：两名角色 4%+10% → 合并 14%，图标只挂一份")

    # ---- A3：同一角色多等级取较大 --------------------------------------
    _ids({201: [12204, 12227], 202: []})   # 4% + 15%，同一 status 8001
    c = _make([201, 202])
    B.passive_inject(c)
    for o in (0, 1):
        uid = B._unit_uid(c, o)
        p = (c.state.get("passive_status_params") or {}).get((uid, 8001))
        assert p and int(p[2]) == 15, (o, p)
    print("A3 OK：同一角色 4%/15% → 取较大 15%（等级不叠加）")

    # ---- A4：type4 Command 味方全体 ------------------------------------
    _ids({201: [12285], 202: []})          # STR+3，status 8102
    c = _make([201, 202])
    calls = _record()
    B.passive_inject(c)
    B._status_append = orig_append
    f0, p0 = B._attr_mods(c, 0)
    assert int(p0.get(6) or 0) == 3, p0          # 持有者：状态账本
    f1, p1 = B._attr_mods(c, 1)
    assert int(p1.get(6) or 0) == 0, p1          # 非持有者：不走账本
    pt1 = B._fx_party_at(c, 1)
    assert int(pt1.get("str_pct") or 0) == 3, pt1
    u1 = B._unit_uid(c, 1)
    assert (u1, 8102) in calls, calls[-20:]
    assert any(e and int(e[1]) == 8102
               for e in (c.state.get("aura_display") or [])), \
        c.state.get("aura_display")
    print("A4 OK：Command STR+3 → 持有者账本 3%、友军 aura 3% + 图标")

    # ---- A5：Command 持有者战斗不能 → 撤图标/数值 -----------------------
    c.state["role_hp"][0] = 0
    B._aura_display_refresh(c)
    pt1 = B._fx_party_at(c, 1)
    assert int(pt1.get("str_pct") or 0) == 0, pt1
    assert (u1, 8102) not in (c.state.get("passive_status") or []), \
        c.state.get("passive_status")
    print("A5 OK：Command 持有者战斗不能 → 友军 aura 图标/数值撤回")

    # ---- A6：敵全体被动 -------------------------------------------------
    _ids({201: [142531], 202: []})         # マッドネススマイル
    c = _make([201, 202])
    calls = _record()
    B.passive_inject(c)
    B._status_append = orig_append
    efo = B.enemy_first_order(c)
    for eo in (efo, efo + 1):
        ids = [int(it.get("id") or 0)
               for it in ((c.state.get("pstatus") or {}).get(str(eo))
                          or [])]
        for aid in (13150, 13151, 13152):
            assert aid in ids, (eo, aid, ids)
        eu = B._enemy_uid(c, eo)
        assert (eu, 13150) in calls, (eu, calls[-20:])
    print("A6 OK：敵全体被动 マッドネススマイル 对每只敌人都挂 + 图标")

    # ---- A7：Command 断気（敌全体） -------------------------------------
    _ids({201: [125561], 202: []})
    c = _make([201, 202])
    calls = _record()
    B._command_named_signal(c, 0, None, event="action_end", owner_only=True)
    B._status_append = orig_append
    efo = B.enemy_first_order(c)
    for eo in (efo, efo + 1):
        keys = [b.get("key") for b in
                (B._fx_role(c, eo).get("named_buffs") or [])]
        assert "断気" in keys, (eo, keys)
        eu = B._enemy_uid(c, eo)
        assert (eu, 190081) in calls, (eu, calls[-20:])
    print("A7 OK：Command 断気 行动结束 → 每只敌人获得 + 图标")

    # ---- A8：非开场型敵全体（転生流舞 SPD-3）--------------------------
    _ids({201: [12298], 202: []})
    c = _make([201, 202])
    B.passive_inject(c)
    efo = B.enemy_first_order(c)
    for eo in (efo, efo + 1):
        flat, _p = B._attr_mods(c, eo)
        assert int(flat.get(10) or 0) == -3, (eo, flat)   # case525 vt=1 固定值
    _f0, _p0 = B._attr_mods(c, 0)
    assert int(_f0.get(10) or 0) == 0, _f0     # 不再挂到玩家自己
    print("A8 OK：転生流舞 SPD-3 → 敌全体（玩家自身不受影响）")

    # ---- A9：非开场型敵全体（魅了 クリティカル率-25%）------------------
    _ids({201: [165531], 202: []})
    c = _make([201, 202])
    B.passive_inject(c)
    efo = B.enemy_first_order(c)
    for eo in (efo, efo + 1):
        m = B._combat_status_mods(c, eo)
        assert int(m.get("crit_rate") or 0) == -25, (eo, m)
    m0 = B._combat_status_mods(c, 0)
    assert int(m0.get("crit_rate") or 0) == 0, m0
    print("A9 OK：魅了 クリティカル率-25% → 敌全体（玩家自身不受影响）")
finally:
    B._passive_skill_ids = orig_sids
    B._status_append = orig_append

print("ALL OK（scope all）")
