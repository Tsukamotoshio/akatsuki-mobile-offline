# -*- coding: utf-8 -*-
"""wa202：属性有効率（已验证走 attr 51-58）+ 狂気的数值部分。

- 属性有効率：case 542-557 → RoleAttribute 51-58，_element_total_mult 读取。
- 狂気（142521-4）：battle_start 全队 2 回合；
  被伤害减少无视 40/60/80/100%；
  攻击战技时按 40/60/80/100% 发动 6 Hit × AGL×3600 追击，CP-10/Hit。
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import passive_stacking_audit as SA  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

nb = B._passive_named_buffs()

# ---- T1：表 -------------------------------------------------------------
assert nb["狂気"]["trigger"] == "battle_start"
assert nb["狂気"]["target"] == "party"
assert nb["狂気"]["turns"] == 2
for sid, ign in (("142521", 40), ("142522", 60),
                 ("142523", 80), ("142524", 100)):
    e = nb["狂気"]["source_effects"][sid]
    assert e["dmg_reduce_ignore"] == ign, (sid, e)
    assert e["pursuit"] == {"chance": ign, "hits": 6, "stat": 13,
                            "mult": 3600, "cp": 10}, (sid, e)
print("T1 OK：狂気表（4 级 / 无视减伤 / 追击）")

_orig_sids = B._passive_skill_ids
_orig_random = random.random
_cycle = {"v": 0.0}
random.random = lambda: _cycle["v"]


def _new_with(sid, two=False):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    if two:
        c.state["deploy"] = [201, 202]
        c.state["role_hp"] = [10000, 10000]
        c.state["role_hp_max"] = [10000, 10000]
    else:
        c.state["deploy"] = [201]
        c.state["role_hp"] = [10000]
        c.state["role_hp_max"] = [10000]
    SA._inject(c)
    return c


def _buffs(c, o, key):
    return [b for b in (B._fx_role(c, o).get("named_buffs") or [])
            if b.get("key") == key]


try:
    # ---- T2：属性有効率 → attr 54（风，**守方**） ----------------------
    # wa245 修正：RoleAttribute 51-57 是「受到该属性伤害的倍率」，
    # 不是攻方增伤。風の信仰 風-30 = 被风打时 150→120 / 100→70。
    c = SA._setup(19505)           # 風の信仰：風属性有効率-30（add 11125）
    SA._inject(c)
    _flat, _pct = B._attr_mods(c, 0)
    assert int(_flat.get(54, 0)) == -30, (_flat, _pct)
    c0 = SA._setup(201)
    SA._inject(c0)
    efo = B.enemy_first_order(c)
    # 玩家 0 作为**守方**挨敌方风属性攻击：倍率应低 0.3
    m0, _, _ = B._element_total_mult(c0, efo, 0, 4)
    m1, _, _ = B._element_total_mult(c, efo, 0, 4)
    assert abs(m1 - m0 * 0.7) < 0.001, (m0, m1)
    # 攻方带同被动不应减少自己打出去的风伤害（方向修正）
    a0, _, _ = B._element_total_mult(c0, 0, efo, 4)
    a1, _, _ = B._element_total_mult(c, 0, efo, 4)
    assert abs(a0 - a1) < 0.001, (a0, a1)
    print("T2 OK：属性有効率（風-30）守方受击 %.2f → %.2f；攻方不受影响"
          % (m0, m1))

    # ---- T3：狂気 battle_start 授予 ------------------------------------
    c = _new_with(142521, two=True)
    for o in (0, 1):
        lst = _buffs(c, o, "狂気")
        assert len(lst) == 1, (o, lst)
        assert lst[0]["effects"]["dmg_reduce_ignore"] == 40, lst[0]
        assert lst[0]["effects"]["pursuit"]["chance"] == 40, lst[0]
        agg = B._named_buff_agg(c, o)
        assert agg["dmg_reduce_ignore"] == 40, agg
        assert agg["pursuit"] and agg["pursuit"][0]["mult"] == 3600, agg
    print("T3 OK：狂気 全队 2 回合（无视减伤40 / 追击40%）")

    # ---- T4：142524 是 100% / 100% -------------------------------------
    c = _new_with(142524)
    agg = B._named_buff_agg(c, 0)
    assert agg["dmg_reduce_ignore"] == 100, agg
    assert agg["pursuit"][0]["chance"] == 100, agg
    print("T4 OK：狂気 142524 无视减伤100 / 追击100%")

    # ---- T5：无视减伤实际提升伤害 --------------------------------------
    # 给敌人挂 706 +100%（最终减伤100%）；狂気 40% → 只按 60% 减伤。
    _orig_uniform = random.uniform
    random.uniform = lambda a, b: 1.0
    try:
        def _dmg():
            c = _new_with(142521)
            efo = B.enemy_first_order(c)
            c.state.setdefault("pstatus", {})[str(efo)] = [
                {"id": 999, "case": 706,
                 "params": [1, 1, 100, 0, 0, 0]}]
            _cycle["v"] = 0.99
            return B.player_damage(c, 0, 124051, efo)[0]
        _with = _dmg()
        # 对照：去掉狂気 buff 后再打
        c = _new_with(142521)
        efo = B.enemy_first_order(c)
        c.state.setdefault("pstatus", {})[str(efo)] = [
            {"id": 999, "case": 706, "params": [1, 1, 100, 0, 0, 0]}]
        B._fx_role(c, 0)["named_buffs"] = []
        _cycle["v"] = 0.99
        _without = B.player_damage(c, 0, 124051, efo)[0]
        assert _with > _without, (_with, _without)
        print("T5 OK：狂気无视减伤 伤害 %d → %d" % (_without, _with))
    finally:
        random.uniform = _orig_uniform

    # ---- T6：追撃 6 Hit × AGL×3600 / CP-10 ----------------------------
    c = _new_with(142521)
    efo = B.enemy_first_order(c)
    hps = [10 ** 9]
    hp_after = {efo: hps[0]}
    dmg_float = {}
    role_upd = {}
    c.state["cp"] = {efo: 200}
    agl = B._player_combat_attr(c, 0, 13)
    per = max(1, int(round(agl * 3600)))
    _cycle["v"] = 0.0
    total = B._apply_rengeki(
        c, 0, efo, hps, hp_after, dmg_float, role_upd,
        cfg={"chance": 100, "hits": 6, "stat": 13, "mult": 3600,
             "cp": 10, "label": "狂気・追撃"})
    assert total == per * 6, (total, per, agl)
    assert int(c.state["cp"].get(efo) or 0) == 140, c.state["cp"]
    print("T6 OK：狂気追撃 6×AGL×3600（%d×6=%d），CP 200→140"
          % (per, total))

    # ---- T7：追击概率未命中 -------------------------------------------
    c = _new_with(142521)
    efo = B.enemy_first_order(c)
    hps = [10 ** 9]
    _cycle["v"] = 0.99
    total = B._apply_rengeki(
        c, 0, efo, hps, {}, {}, {},
        cfg={"chance": 40, "hits": 6, "stat": 13, "mult": 3600,
             "cp": 10, "label": "狂気・追撃"})
    assert total == 0
    print("T7 OK：狂気追撃 40% 未命中不结算")
finally:
    random.random = _orig_random
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa202）")
