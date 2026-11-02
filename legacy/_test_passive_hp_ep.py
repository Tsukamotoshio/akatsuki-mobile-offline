# -*- coding: utf-8 -*-
"""③⁸⁶ case512/514（MaxHP/MaxEP）被动/Command 全队化 + 限时回落。

H1  作用域判定：122321「味方全体」= 全队；200011「自身」= 单人
H2  味方全体 HP+3% → 两名队员 MaxHp 1000 → 1030，开局回满
H3  同一 status id 不同数值不叠加：3% + 5% → 取 5%
H4  限时 HP+40%/2ターン：1500 → 两次行动后 1100，当前 HP 夹紧
H5  自身 EP+50 → _max_ep / 当前 EP +50，224 MaxEp+Ep
H6  Command HP+3%（type4）→ 全队生效
H7  公会 HP% 与被动 HP% 相加：1000 +20% +3% → 1230
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import passive_stacking_audit as SA  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

orig_sids = B._passive_skill_ids
orig_guild = B._guild_battle_bonus


def _new(skills, hp=(1000, 1000), guild_pct=0, per_rid=None):
    if per_rid is not None:
        B._passive_skill_ids = lambda conn, r: [
            int(x) for x in (per_rid.get(int(r)) or [])]
    else:
        B._passive_skill_ids = lambda conn, r: [int(x) for x in skills]
    if guild_pct:
        B._guild_battle_bonus = lambda conn: {
            "hp_pct": guild_pct, "ep_flat": 0, "spd_pct": 0,
            "str_pct": 0, "ats_pct": 0, "def_pct": 0, "adf_pct": 0}
    else:
        B._guild_battle_bonus = lambda conn: {}
    c = SA._setup(201)
    c.state["deploy"] = [201, 202]
    c.state["role_hp"] = [hp[0], hp[1]]
    c.state["role_hp_max"] = [hp[0], hp[1]]
    c.state["role_hp_base_max"] = [hp[0], hp[1]]
    c.state["guild_bonus"] = {}
    c.state["in_battle"] = True
    c.state["battle_start_attr_done"] = False
    B.passive_inject(c)
    B.apply_guild_battle_bonus(c)
    return c


try:
    # ---- H1：作用域 -----------------------------------------------------
    assert B._passive_party_scope(122321) is True
    assert B._passive_party_scope(200011) is False
    assert B._passive_party_scope(12354) is True       # Command
    print("H1 OK：味方全体/自身/Command 作用域判定")

    # ---- H2：全队 HP+3% ------------------------------------------------
    c = _new([], per_rid={201: [122321], 202: []})
    assert c.state["role_hp_max"] == [1030, 1030], c.state["role_hp_max"]
    assert c.state["role_hp"] == [1030, 1030], c.state["role_hp"]
    print("H2 OK：味方全体 HP+3% → 两人 MaxHp/Hp 1030")

    # ---- H3：同角色取最大 / 不同角色叠加 --------------------------------
    c = _new([], per_rid={201: [122321, 122322], 202: []})
    assert c.state["role_hp_max"] == [1050, 1050], c.state["role_hp_max"]
    c = _new([], per_rid={201: [122321], 202: [122322]})
    assert c.state["role_hp_max"] == [1080, 1080], c.state["role_hp_max"]
    print("H3 OK：同一角色 3%+5% 取5%；两名角色各自 3%/5% → 叠加 8%")

    # ---- H4：限时 HP+40% ----------------------------------------------
    c = _new([], per_rid={201: [128381], 202: []})
    # 8047 10% + 9094 40%/2t
    assert c.state["role_hp_max"] == [1500, 1500], c.state["role_hp_max"]
    assert len(c.state.get("passive_timed") or []) == 2
    # PR #22 复审：换人时 passive_inject(preserve_timed=True) 不能重置
    # 仍在倒数的限时被动；left 必须原样保留。
    _before = [(str(it.get("uid")), int(it.get("add") or 0),
                int(it.get("owner", -1)), int(it.get("left") or 0))
               for it in c.state["passive_timed"]]
    B.passive_inject(c, preserve_timed=True)
    _after = [(str(it.get("uid")), int(it.get("add") or 0),
               int(it.get("owner", -1)), int(it.get("left") or 0))
              for it in c.state["passive_timed"]]
    assert _before == _after, ("换人后限时被动账本被重置", _before, _after)
    B._status_tick(c, 0)
    B._status_tick(c, 0)
    assert c.state["role_hp_max"] == [1100, 1500], c.state["role_hp_max"]
    assert c.state["role_hp"] == [1100, 1500], c.state["role_hp"]
    assert len(c.state.get("passive_timed") or []) == 1
    B._status_tick(c, 1)
    B._status_tick(c, 1)
    assert c.state["role_hp_max"] == [1100, 1100], c.state["role_hp_max"]
    print("H4 OK：HP+40%/2ターン 到期回落（各自行动结束计时）")

    # ---- H5：自身 EP+50 ------------------------------------------------
    c = _new([], hp=(10000, 10000), per_rid={201: [200011]})
    base = B._max_ep(c, 0)
    flat, pct = B._attr_mods(c, 0)
    assert int(flat.get(4, 0)) == 50, (flat, pct)
    assert int(B._attr_mods(c, 1)[0].get(4, 0)) == 0, B._attr_mods(c, 1)
    assert B._ep_get(c, 0) == base, (B._ep_get(c, 0), base)
    _attrs = [s[0] for m, u, s, _x in c.pushes
              if m == B.R.C_BATTLE and u and u[0] == [224]
              and s and s[0]]
    assert any(int(x[1]) == 4 for x in _attrs), _attrs[-10:]
    assert any(int(x[1]) == 3 for x in _attrs), _attrs[-10:]
    print("H5 OK：自身 EP+50 → MaxEp/Ep 同步（%d，仅 Order0）" % base)

    # ---- H6：Command HP+3% ---------------------------------------------
    c = _new([], per_rid={201: [12354], 202: []})
    assert c.state["role_hp_max"] == [1030, 1030], c.state["role_hp_max"]
    print("H6 OK：Command HP+3% 全队生效")

    # ---- H7：公会 + 被动 HP% 相加 --------------------------------------
    c = _new([], per_rid={201: [122321], 202: []}, guild_pct=20)
    assert c.state["role_hp_max"] == [1230, 1230], c.state["role_hp_max"]
    assert c.state["role_hp"] == [1230, 1230], c.state["role_hp"]
    print("H7 OK：公会20% + 被动3% → 1230（相加，不叠乘）")
finally:
    B._passive_skill_ids = orig_sids
    B._guild_battle_bonus = orig_guild

print("ALL OK（passive hp/ep）")
