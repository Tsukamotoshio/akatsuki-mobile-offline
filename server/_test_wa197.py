# -*- coding: utf-8 -*-
"""wa197：文本被动第九批——必暴击 / 出招 AT / 行动结束 AT15。

133591/2/3：
  - 「瞬迅剣・改」使用时 30/60/100% 概率本次伤害必暴击（1 回合）
  - 「プリズムキャリバー・極」造成伤害时自身 AT+5/15/25
1334171-3 / 1334261-3：
  - 「プリズムキャリバー・SP/烈」造成伤害时自身 AT+15/20/25
142191-5：
  - 战技/魔法使用后，15/20/25/30/35% 概率行动结束 AT+15
"""
import json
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


def _f(sid):
    return (tbl.get(str(sid)) or {}).get("on_use_force_crit") or {}


def _sa(sid):
    return (tbl.get(str(sid)) or {}).get("on_use_self_at") or {}


def _a15(sid):
    return (tbl.get(str(sid)) or {}).get("action_end_at15") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _f(133591) == {"skill": "瞬迅剣・改", "chance": 30, "turns": 1}
assert _f(133592)["chance"] == 60 and _f(133593)["chance"] == 100
assert _sa(133591) == {"skill": "プリズムキャリバー・極", "at": 5}
assert _sa(133593)["at"] == 25
assert _sa(1334171) == {"skill": "プリズムキャリバー・SP", "at": 15}
assert _sa(1334263)["at"] == 25
assert _a15(142191) == {"chance": 15, "at": 15}
assert _a15(142195)["chance"] == 35
print("T1 OK：必暴击/出招AT/AT15 解析")

_orig_sids = B._passive_skill_ids
_orig_random = random.random
_cycle = {"v": 0.0}
random.random = lambda: _cycle["v"]


def _new_with(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [10000]
    c.state["role_hp_max"] = [10000]
    return c


try:
    # ---- T2：133593 100% 必暴击 ---------------------------------------
    c = _new_with(133593)
    _cycle["v"] = 0.0
    B._text_on_use_pre(c, 0, 133580)       # 瞬迅剣・改
    assert int(B._fx_role(c, 0).get("force_crit_turns") or 0) == 1
    efo = B.enemy_first_order(c)
    dmg, crit, elem = B.player_damage(c, 0, 133580, efo)
    assert crit is True, (dmg, crit)
    print("T2 OK：133593 瞬迅剣・改 → 必暴击")

    # ---- T3：133591 30% 概率 ------------------------------------------
    c = _new_with(133591)
    _cycle["v"] = 0.9
    B._text_on_use_pre(c, 0, 133580)
    assert int(B._fx_role(c, 0).get("force_crit_turns") or 0) == 0
    _cycle["v"] = 0.0
    B._text_on_use_pre(c, 0, 133580)
    assert int(B._fx_role(c, 0).get("force_crit_turns") or 0) == 1
    print("T3 OK：133591 30% 未命中/命中")

    # ---- T4：133591 プリズムキャリバー・極 → AT+5 ---------------------
    c = _new_with(133591)
    c.state["atb"] = [[0, 100, 100, 0]]
    B._text_on_use_post(c, 0, 133584, True)
    atb0 = next(u for u in c.state["atb"] if int(u[0]) == 0)
    assert int(atb0[2]) == 95, atb0
    print("T4 OK：プリズムキャリバー・極 → ATB 100→95（AT+5）")

    # ---- T5：142191 战技后 15% 行动结束 AT+15 -------------------------
    c = _new_with(142191)
    c.state["atb"] = [[0, 100, 100, 0]]
    B._text_on_use_post(c, 0, 133580, True)   # 战技 → pending
    assert B._fx_role(c, 0).get("text_at15_pending") is True
    _cycle["v"] = 0.0
    B._passive_text_action_end(c, 0)
    atb0 = next(u for u in c.state["atb"] if int(u[0]) == 0)
    assert int(atb0[2]) == 85, atb0
    print("T5 OK：142191 战技后 15% → 行动结束 ATB 100→85（AT+15）")

    # ---- T6：普通攻击/未造成伤害不触发 --------------------------------
    c = _new_with(133591)
    c.state["atb"] = [[0, 100, 100, 0]]
    B._text_on_use_post(c, 0, 133584, False)
    atb0 = next(u for u in c.state["atb"] if int(u[0]) == 0)
    assert int(atb0[2]) == 100, atb0
    # 142191：普通攻击（type1）不设 pending
    c = _new_with(142191)
    B._text_on_use_post(c, 0, 8012, True)
    assert not B._fx_role(c, 0).get("text_at15_pending")
    print("T6 OK：未造成伤害 / 普通攻击不触发")
finally:
    random.random = _orig_random
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa197）")
