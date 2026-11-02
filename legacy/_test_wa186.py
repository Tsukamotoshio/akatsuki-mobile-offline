# -*- coding: utf-8 -*-
"""wa186：被动数值叠加（合成数据，精确断言）。

S1 个人 typ3 + Command typ4：STR/会心/伤害% 在每个 Order 上只算一次
S2 观察面板 24/19/21 与账本一致
S3 伤害公式：STR(1.25) × 伤害%(1.75) 精确对照
S4 敌对全体被动：两个玩家的 debuff 在敌人身上相加；同 add 去重
S5 event23 盾叠加：770 ×2 + 768 ×1 依次消耗
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import quests as Q  # noqa: E402
import role_attrs as RA  # noqa: E402
import player_data as PD  # noqa: E402

Q.persist = lambda conn: None


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa186"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


FAKE_PASSIVES = {
    "900101": {"type": 3},
    "900102": {"type": 4},
    "900103": {"type": 3},
    "900104": {"type": 4},
    "900105": {"type": 4},
    "900201": {"type": 3},
    "900202": {"type": 3},
    "900203": {"type": 3},
    "900301": {"type": 3},
    "900106": {"type": 4},
    "900110": {"type": 3},
    "900111": {"type": 4},
}
FAKE_ADDS = {
    # order0：个人 STR+10 / 会心+5 / 暴伤+20
    "900101": [[900001, [0, 2, 10, 0, 0, 0], 1],
               [900002, [0, 1, 5, 0, 0, 0], 1],
               [900003, [0, 20, 0, 0, 0, 0], 1],
               [900012, [0, 2, 10, 0, 0, 0], 1],
               [900014, [0, 2, 10, 0, 0, 0], 1]],
    # order1：Command STR+15 / 会心+8 / 技能类型伤害+50 / ATS+15 / DEF+20
    "900102": [[900004, [0, 2, 15, 0, 0, 0], 1],
               [900005, [0, 1, 8, 0, 0, 0], 1],
               [900006, [0, 0, 0, 50, 50, 0], 1],
               [900011, [0, 2, 15, 0, 0, 0], 1],
               [900013, [0, 2, 20, 0, 0, 0], 1]],
    # order2：个人 STR+20 / 会心+10
    "900103": [[900007, [0, 2, 20, 0, 0, 0], 1],
               [900008, [0, 1, 10, 0, 0, 0], 1]],
    # order3：Command 伤害+25% + 第二个 Command STR+30%
    "900104": [[900009, [0, 2, 25, 0, 0, 0], 1]],
    "900105": [[900010, [0, 2, 30, 0, 0, 0], 1]],
    # 敌对全体：STR-10 / STR-15
    "900201": [[900021, [1, 2, 10, 0, 0, 0], 1]],
    "900202": [[900022, [1, 2, 15, 0, 0, 0], 1],
               [900023, [1, 1, 70, 0, 0, 0], 1]],
    "900203": [[900021, [1, 2, 10, 0, 0, 0], 1]],
    # 盾：770×2 + 768×1（20059 = 全元素）
    "900301": [[900031, [2, 0, 0, 0, 0, 0], 1],
               [900032, [0, 20059, 100, 0, 0, 0], 1]],
    # Command 盾：770×1，应复制给全队
    "900106": [[900033, [0, 0, 0, 0, 0, 0], 1]],
    # 706 受击减伤：个人 +10 / Command +20
    "900110": [[900041, [0, 2, 10, 0, 0, 0], 1]],
    "900111": [[900042, [0, 2, 20, 0, 0, 0], 1]],
}
FAKE_CASES = {
    "900001": 516, "900002": 538, "900003": 1080,
    "900004": 516, "900005": 678, "900006": 1068,
    "900007": 516, "900008": 538,
    "900009": 702, "900010": 516,
    "900011": 520, "900012": 520,
    "900013": 518, "900014": 518,
    "900021": 517, "900022": 517, "900023": 703,
    "900031": 770, "900032": 768, "900033": 770,
    "900041": 706, "900042": 706,
}
FAKE_META = {}
for _aid_s, _case in FAKE_CASES.items():
    _aid = int(_aid_s)
    _ev = 23 if _case in (768, 770) else 0
    _cap = 2 if _aid == 900031 else (1 if _aid == 900032 else 0)
    FAKE_META[str(_aid)] = {
        "case": _case, "caseParams": [0, 0, 0, 0, 0, 0],
        "event": _ev, "eventCounterCap": _cap,
        "context": 7, "iconId": 0,
    }


def make_conn(deploy):
    c = C({"deploy": list(deploy), "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["wa186"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [10000000.0], "atk": 9301,
        "atk_list": [9301], "hp_override": True, "enemy_cp": 0,
    })
    c.state["role_hp"] = [10000] * len(deploy)
    c.state["role_hp_max"] = [10000] * len(deploy)
    return c


def totals(c, o):
    flat, pct = B._attr_mods(c, o)
    pt = B._fx_party_at(c, o) or {}
    fx = B._fx_role(c, o) or {}
    _rows = ((fx.get("dmg_by_skill_type") or [])
             + (pt.get("dmg_by_skill_type") or []))
    return {
        "str": float(pct.get(6, 0)) + float(pt.get("str_pct") or 0),
        "crit": float(fx.get("crit") or 0) + float(pt.get("crit") or 0),
        "dmg": (float(fx.get("dmg_pct") or 0)
                + float(pt.get("dmg_pct") or 0)
                + sum(max(float(r[2]), float(r[3])) for r in _rows)),
    }


def with_fakes(ids_map, enemy_set):
    B._passive_skill_ids = lambda conn, rid: list(
        ids_map.get(int(rid), []))
    B._skill_passives = lambda: FAKE_PASSIVES
    B._skill_adds = lambda: FAKE_ADDS
    B._status_cases = lambda: FAKE_CASES
    B._status_meta = lambda: FAKE_META
    B._passive_enemy_debuff_ids = lambda: set(enemy_set)


def restore(orig):
    (B._passive_skill_ids, B._skill_passives, B._skill_adds,
     B._status_cases, B._status_meta, B._passive_enemy_debuff_ids) = orig


ORIG = (B._passive_skill_ids, B._skill_passives, B._skill_adds,
        B._status_cases, B._status_meta, B._passive_enemy_debuff_ids)

try:
    # ---- S1/S2：个人 typ3 + Command typ4 叠加 -------------------------
    with_fakes({2505: ["900101"], 302: ["900102"],
                62112: ["900103"], 62006: ["900104", "900105"]}, set())
    c = make_conn([2505, 302, 62112, 62006])
    B.passive_inject(c)
    c.state["pstatus"] = {}
    exp_str = {0: 55, 1: 45, 2: 65, 3: 45}
    exp_crit = {0: 13, 1: 8, 2: 18, 3: 8}
    exp_dmg = {0: 75, 1: 75, 2: 75, 3: 75}
    for o in range(4):
        t = totals(c, o)
        assert int(t["str"]) == exp_str[o], (o, t)
        assert int(t["crit"]) == exp_crit[o], (o, t)
        assert int(t["dmg"]) == exp_dmg[o], (o, t)
        obs = B._observe_values(c, o)
        assert int(obs["crit"]) == exp_crit[o], (o, obs)
        assert int(obs["dmg"]) == exp_dmg[o], (o, obs)
        assert int(obs["crit_extra"]) == (70 if o == 0 else 50), (o, obs)
    print("S1/S2 OK：4 人 STR/会心/伤害% 与观察面板叠加正确")

    # ---- S7：ATS / DEF 跨来源叠加 ------------------------------------
    _f0, p0 = B._attr_mods(c, 0)
    _pt0 = B._fx_party_at(c, 0)
    assert int(p0.get(8) or 0) == 10, p0
    assert int((_pt0.get("attr_pct") or {}).get(8) or 0) == 15, _pt0
    _f1, p1 = B._attr_mods(c, 1)
    _pt1 = B._fx_party_at(c, 1)
    assert int(p1.get(8) or 0) == 15, p1
    assert int((_pt1.get("attr_pct") or {}).get(8) or 0) == 0, _pt1
    _orig_ra = RA.player_attrs
    RA.player_attrs = lambda conn, rid, uid: {7: 1000.0, 8: 1000.0}
    try:
        assert int(round(B._player_combat_attr(c, 0, 7))) == 1300
        assert int(round(B._player_combat_attr(c, 1, 7))) == 1200
    finally:
        RA.player_attrs = _orig_ra
    print("S7 OK：ATS 10+15=25%；DEF 10+20=30%（持有者只算一次）")

    # ---- S9：魔法 ATS% 叠加（个人 10 + Command 15）-------------------
    B.PLAYER_DMG_RANDOM = 0.0
    for o in range(4):
        fx = B._fx_role(c, o)
        if fx:
            fx["crit"] = 0.0
    for au in c.state["passive_fx"].get("auras") or []:
        au["crit"] = 0.0
    _orig_ra = RA.player_attrs
    _orig_bm = B._battle_meta
    _bm = dict(_orig_bm())
    _bm["900401"] = [100.0, 1, 0, 0, 4, 1, 0]     # magic / power100
    RA.player_attrs = lambda conn, rid, uid: {6: 1000.0, 8: 1000.0}
    B._battle_meta = lambda: _bm
    try:
        efo = B.enemy_first_order(c)
        d, crit, _ = B.player_damage(c, 0, 900401, efo)
        assert not crit
        adf = B._enemy_combat_attr(c, efo, 9, magic=True)
        exp = max(1, int(round((1000.0 * 1.25 - adf) * 1.75)))
        assert d == exp, (d, exp, adf)
    finally:
        RA.player_attrs = _orig_ra
        B._battle_meta = _orig_bm
    print("S9 OK：魔法 ATS 10+15=25%，伤害公式精确对照")

    # ---- S3：伤害公式精确对照 ----------------------------------------
    B.PLAYER_DMG_RANDOM = 0.0
    for o in range(4):
        fx = B._fx_role(c, o)
        if fx:
            fx["crit"] = 0.0
    for au in c.state["passive_fx"].get("auras") or []:
        au["crit"] = 0.0
    efo = B.enemy_first_order(c)
    # 固定基础 STR 1000，避免角色/装备数据干扰
    _orig_ra = RA.player_attrs
    RA.player_attrs = lambda conn, rid, uid: {6: 1000.0, 8: 1000.0}
    try:
        d1, crit1, _ = B.player_damage(c, 0, 8012, efo)
        assert not crit1
        base = 1000.0
        dfn = B._enemy_combat_attr(c, efo, 7)
        # STR 10+15+30=55%（相加），伤害%在减防之后 ×1.75
        exp_d1 = max(1, int(round((base * 1.55 - dfn) * 1.75)))
        assert d1 == exp_d1, (d1, exp_d1, base, dfn)
        # 无被动基准
        with_fakes({}, set())
        B.passive_inject(c)
        c.state["pstatus"] = {}
        d0, _, _ = B.player_damage(c, 0, 8012, efo)
        exp_d0 = max(1, int(round(base - dfn)))
        assert d0 == exp_d0, (d0, exp_d0, base, dfn)
    finally:
        RA.player_attrs = _orig_ra
    print("S3 OK：伤害 %d（无被动）→ %d（STR1.55、伤害1.75）"
          % (d0, d1))

    # ---- S4：敌对全体叠加 + 同 add 去重 ------------------------------
    with_fakes({2505: ["900201"], 302: ["900202"]}, {900201, 900202})
    c = make_conn([2505, 302, 62112, 62006])
    B.passive_inject(c)
    efo = B.enemy_first_order(c)
    # 只清我方临时状态，敌方 debuff 必须保留
    for _k in list(c.state.get("pstatus") or {}):
        if int(_k) < efo:
            c.state["pstatus"].pop(_k)
    _f, epct = B._attr_mods(c, efo)
    assert int(epct.get(6) or 0) == -25, epct
    _emods = B._combat_status_mods(c, efo)
    assert int(_emods.get("dmg_rate") or 0) == -70, _emods
    _f0, p0 = B._attr_mods(c, 0)
    assert int(p0.get(6) or 0) == 0, p0
    with_fakes({2505: ["900201"], 302: ["900203"]}, {900201, 900203})
    c = make_conn([2505, 302, 62112, 62006])
    B.passive_inject(c)
    efo = B.enemy_first_order(c)
    for _k in list(c.state.get("pstatus") or {}):
        if int(_k) < efo:
            c.state["pstatus"].pop(_k)
    _f, epct = B._attr_mods(c, efo)
    assert int(epct.get(6) or 0) == -20, epct
    print("S4 OK：敌方 STR -10/-15 相加 = -25；"
          "不同角色同 add 叠加 = -20")

    # ---- S5：event23 盾叠加 -------------------------------------------
    with_fakes({2505: ["900301"]}, set())
    c = make_conn([2505])
    B.passive_inject(c)
    c.state["pstatus"] = {}
    fx = B._fx_role(c, 0)
    sh = [(s["case"], s["left"]) for s in fx.get("shields") or []]
    assert sh == [(770, 2), (768, 1)], sh
    assert B._passive_shield_take(c, 0, magic=False) is True
    assert B._passive_shield_take(c, 0, magic=False) is True
    assert B._passive_shield_take(c, 0, magic=False) is True
    assert B._passive_shield_take(c, 0, magic=False) is False
    print("S5 OK：770×2 + 768×1 依次消耗，第 4 次无盾")

    # ---- S8：Command 盾复制给全队 -------------------------------------
    with_fakes({302: ["900106"]}, set())
    c = make_conn([2505, 302, 62112, 62006])
    B.passive_inject(c)
    c.state["pstatus"] = {}
    for o in range(4):
        fx = B._fx_role(c, o) or {}
        sh = [(s["case"], s["left"]) for s in fx.get("shields") or []]
        assert sh == [(770, 1)], (o, sh)
    for o in range(4):
        assert B._passive_shield_take(c, o, magic=False) is True, o
    assert B._passive_shield_take(c, 0, magic=False) is False
    print("S8 OK：Command 盾复制给 4 人，各自消耗 1 次")

    # ---- S10：706 受击减伤跨来源叠加（个人+pstatus+Command）----------
    with_fakes({2505: ["900110"], 302: ["900111"]}, set())
    c = make_conn([2505, 302, 62112, 62006])
    B.passive_inject(c)
    c.state["pstatus"] = {"0": [{"id": 900043, "case": 706,
                                 "params": [0, 2, 5, 0, 0, 0],
                                 "left": 99}]}
    _f0, _p0 = B._attr_mods(c, 0)
    _pt0 = B._fx_party_at(c, 0)
    assert int(_p0.get(26) or 0) == 15, _p0          # 10 个人 + 5 pstatus
    assert int((_pt0.get("attr_pct") or {}).get(26) or 0) == 20, _pt0
    _f1, _p1 = B._attr_mods(c, 1)
    _pt1 = B._fx_party_at(c, 1)
    assert int(_p1.get(26) or 0) == 20, _p1          # 持有者只算一次
    assert int((_pt1.get("attr_pct") or {}).get(26) or 0) == 0, _pt1
    _m0 = B._combat_status_mods(c, 0)
    assert int(_m0.get("receive_rate") or 0) == 0, _m0  # 不再双重计数
    print("S10 OK：706 个人10 + pstatus5 + Command20 = 35%，无双重计数")
finally:
    restore(ORIG)

print("ALL OK（wa186）")
