# -*- coding: utf-8 -*-
"""wa200：其他净化/解除系。

- 128541/2/3、128582/3/4：クラフト使用時に自身全状態異常解除。
- 120180/1/2：被伤害时 50/70/100% 解除敌方全体戦闘不能回避 + 敌 CP-50。
- 12390/160691-3/160731-3/160756-8：通常攻撃/クラフト使用时解除
  味方全体の状態異常；160756 系还包括被伤害时。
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

tbl = B._passive_text_effects()


def _u(sid):
    return (tbl.get(str(sid)) or {}).get("on_use_cleanse") or {}


def _esv(sid):
    return (tbl.get(str(sid)) or {}).get(
        "on_hurt_enemy_survive_clear") or {}


def _pc(sid):
    return (tbl.get(str(sid)) or {}).get("party_cleanse") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _u(128541) == {"chance": 100}
assert _u(128584) == {"chance": 100}
assert _esv(120180) == {"chance": 50, "cp": 50}
assert _esv(120181) == {"chance": 70, "cp": 50}
assert _esv(120182) == {"chance": 100, "cp": 50}
assert _pc(160756) == {"on_attack": True, "on_hurt": True,
                       "on_evade": True}, _pc(160756)
assert _pc(160731) == {"on_attack": True, "on_hurt": False,
                       "on_evade": False}, _pc(160731)
assert _pc(12390)["on_attack"] is True
print("T1 OK：净化/解除解析")

_orig_sids = B._passive_skill_ids
_orig_random = random.random
_cycle = {"v": 0.0}
random.random = lambda: _cycle["v"]


def _new_with(sid, two=False):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    if two:
        c.state["deploy"] = [201, 202]
        c.state["role_hp"] = [1000, 1000]
        c.state["role_hp_max"] = [1000, 1000]
    else:
        c.state["deploy"] = [201]
        c.state["role_hp"] = [1000]
        c.state["role_hp_max"] = [1000]
    return c


def _set_debuff(c, order=0):
    c.state.setdefault("pstatus", {})[str(order)] = [
        {"id": 102, "case": 1047, "left": 99,
         "params": [99, 0, 0, 0, 0, 0]}]


def _has(c, order=0, case=1047):
    return any(int(x.get("case") or 0) == case
               for x in (c.state.get("pstatus") or {}).get(str(order)) or [])


try:
    # ---- T2：128541 使用クラフト → 自身净化 ---------------------------
    c = _new_with(128541)
    _set_debuff(c)
    B._text_on_use_post(c, 0, 124051, False)   # 124051 = type2 craft
    assert not _has(c), c.state["pstatus"]
    print("T2 OK：128541 使用战技 → 解除自身状态异常")

    # ---- T3：120182 被伤害 → 解除敌方 survive + CP-50 -----------------
    c = _new_with(120182)
    efo = B.enemy_first_order(c)
    c.state["enemy_survive"] = {
        str(efo): {"cap": 3, "left": 3, "add": 0}}
    c.state["cp"] = {efo: 100}
    _cycle["v"] = 0.0
    B._apply_player_damage(c, 0, 10)
    rec = c.state["enemy_survive"][str(efo)]
    assert int(rec["left"]) == 0, rec
    assert int(c.state["cp"].get(efo)) == 50, c.state["cp"]
    print("T3 OK：120182 被伤害 → 敌方 survive 清零 / 敌CP 100→50")

    # ---- T4：160756 被伤害 → 全队净化 ---------------------------------
    c = _new_with(160756, two=True)
    _set_debuff(c, 0)
    _set_debuff(c, 1)
    B._apply_player_damage(c, 0, 10)
    assert not _has(c, 0) and not _has(c, 1), c.state["pstatus"]
    print("T4 OK：160756 被伤害 → 全队净化")

    # ---- T5：160756 通常攻击 → 全队净化 -------------------------------
    c = _new_with(160756, two=True)
    _set_debuff(c, 0)
    _set_debuff(c, 1)
    B._text_on_use_post(c, 0, 8012, False)     # 8012 = 通常攻撃
    assert not _has(c, 0) and not _has(c, 1), c.state["pstatus"]
    print("T5 OK：160756 通常攻击 → 全队净化")

    # ---- T6：160731 被伤害不净化（只接攻击） --------------------------
    c = _new_with(160731, two=True)
    _set_debuff(c, 0)
    _set_debuff(c, 1)
    B._apply_player_damage(c, 0, 10)
    assert _has(c, 0) and _has(c, 1), c.state["pstatus"]
    print("T6 OK：160731 被伤害不净化（文本只写通常攻撃/クラフト）")
finally:
    random.random = _orig_random
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa200）")
