# -*- coding: utf-8 -*-
"""wa195：文本被动第七批——125541 系敌 CP / 自身 AT。

125541/2/3：
  2. 通常攻撃/攻撃クラフト/アーツで敵にダメージを与える時、
     対象の敵の CP-30、自身に AT+5/10/15（AT 一次行动只算一次）
  3. 被ダメージ時、戦場の敵全体の CP-30、自身に AT+10/20/30
"""
import json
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

tbl = B._passive_text_effects()


def _d(sid):
    return (tbl.get(str(sid)) or {}).get("on_damage_enemy_cp") or {}


def _h(sid):
    return (tbl.get(str(sid)) or {}).get("on_hurt_enemy_cp") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _d(125541) == {"enemy_cp": 30, "at": 5}, _d(125541)
assert _d(125542) == {"enemy_cp": 30, "at": 10}
assert _d(125543) == {"enemy_cp": 30, "at": 15}
assert _h(125541) == {"enemy_cp": 30, "at": 10}
assert _h(125542) == {"enemy_cp": 30, "at": 20}
assert _h(125543) == {"enemy_cp": 30, "at": 30}
assert not _d(163348) and not _h(163348)
print("T1 OK：125541 系敌 CP/AT 解析")

_orig_sids = B._passive_skill_ids


def _new_with(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    return c


class _Wrap:
    def __init__(self):
        self.at_shift = None

    def __call__(self, conn, *a, **kw):
        self.at_shift = kw.get("at_shift")
        return _orig_push(conn, *a, **kw)


try:
    # ---- T2：fx 字段（wa225：味方全体 → 记 aura，全队生效） -------------
    c = _new_with(125543)
    c.state["deploy"] = [201]
    a = next((x for x in (c.state.get("passive_fx") or {}).get("auras") or []
              if int(x.get("on_damage_enemy_cp") or 0)), None)
    assert a is not None, (c.state.get("passive_fx") or {}).get("auras")
    assert int(a.get("on_damage_enemy_cp") or 0) == 30, a
    assert int(a.get("on_damage_enemy_cp_at") or 0) == 15, a
    assert int(a.get("on_hurt_enemy_cp") or 0) == 30, a
    assert int(a.get("on_hurt_cp_at") or 0) == 30, a
    pt = B._fx_party_at(c, 0)
    assert int(pt.get("on_damage_enemy_cp") or 0) == 30, pt
    assert int(pt.get("on_hurt_cp_at") or 0) == 30, pt
    print("T2 OK：125543 aura 字段 30/15/30/30（全队可见）")

    # ---- T3：被伤害 → 敌全体 CP-30、自身 AT+30 -------------------------
    c = _new_with(125543)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    efo = B.enemy_first_order(c)
    c.state["cp"] = {efo: 100}
    c.state["atb"] = [[0, 100, 100, 0]]
    B._apply_player_damage(c, 0, 10)
    assert int(c.state["cp"].get(efo)) == 70, c.state["cp"]
    atb0 = next(u for u in c.state["atb"] if int(u[0]) == 0)
    assert int(atb0[2]) == 70, atb0
    print("T3 OK：被伤害 敌CP 100→70 / ATB 100→70（AT+30）")

    # ---- T4：自动攻击 → 目标敌 CP-30、AT+15 ---------------------------
    c = _new_with(125543)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [10000]
    c.state["role_hp_max"] = [10000]
    efo = B.enemy_first_order(c)
    c.state["cp"] = {0: 100, efo: 100}
    c.state["pstatus"] = {}
    c.state["atb"] = [[0, 100, 0, 0], [efo, 10, 90, 1]]
    # wa264 起自动战斗「先走位、射程内才打」：把 Order0 放到敌人相邻格，
    # 否则远距离回合只走位、测不到命中后的 CP/AT。
    _ep = B._enemy_pos(c, efo)
    c.state["player_pos_by_order"] = {"0": (_ep[0], max(0, _ep[1] - 1))}
    w = _Wrap()
    _orig_push = B.push_action
    B.push_action = w
    try:
        ok = B.on_action_request(c, [1])
    finally:
        B.push_action = _orig_push
    assert ok
    # 100 -30（文本） +5（受击 CP） = 75
    assert int(c.state["cp"].get(efo)) == 75, c.state["cp"]
    assert w.at_shift == 15, w.at_shift
    print("T4 OK：自动攻击 敌CP 100→75 / AT+15")

    # ---- T5：手动攻击 → 同 --------------------------------------------
    c = _new_with(125543)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [10000]
    c.state["role_hp_max"] = [10000]
    efo = B.enemy_first_order(c)
    c.state["cp"] = {0: 100, efo: 100}
    c.state["pstatus"] = {}
    strs = [json.dumps([1]), json.dumps([efo + 1]), json.dumps(8012),
            json.dumps({"x": 7, "y": 4})]
    w = _Wrap()
    _orig_push = B.push_action
    B.push_action = w
    try:
        ok = B.on_player_attack(c, strs, False)
    finally:
        B.push_action = _orig_push
    assert ok
    assert int(c.state["cp"].get(efo)) == 75, c.state["cp"]
    assert w.at_shift == 15, w.at_shift
    print("T5 OK：手动普攻 敌CP 100→75 / AT+15")
finally:
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa195）")
