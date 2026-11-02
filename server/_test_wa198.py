# -*- coding: utf-8 -*-
"""wa198：文本被动第十批——被伤害后解除自身状态异常/能力低下。

163311-3：敵のダメージを受けた時、80% 概率自身全状態異常解除
163348-50：同 100%
163379-81 / 1632171-3：戦闘開始時/被ダメージ後、自身の状態異常/能力低下解除

注意：120180 的「敵全体の戦闘不能回避を解除」和 160756 的「味方全体の
状態異常を解除」不是自身净化，已排除。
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


def _c(sid):
    return (tbl.get(str(sid)) or {}).get("on_hurt_cleanse") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _c(163311) == {"chance": 80}, _c(163311)
assert _c(163312) == {"chance": 80} and _c(163313) == {"chance": 80}
assert _c(163348) == {"chance": 100}, _c(163348)
assert _c(163379) == {"chance": 100} and _c(1632171) == {"chance": 100}
# 非自身净化不能误收
assert not _c(120180) and not _c(160756), (_c(120180), _c(160756))
print("T1 OK：on_hurt_cleanse 解析与误收排除")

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
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    return c


def _set_debuffs(c):
    c.state["pstatus"] = {"0": [
        {"id": 102, "case": 1047, "left": 99, "params": [99, 0, 0, 0, 0, 0]},
        {"id": 1080, "case": 519, "left": 5, "params": [5, 2, 20, 0, 0, 0]},
        {"id": 1081, "case": 1080, "left": 5, "params": [5, 0, 0, 0, 0, 0]},
    ]}


def _has_case(c, case):
    return any(int(x.get("case") or 0) == case
               for x in (c.state.get("pstatus") or {}).get("0") or [])


try:
    # ---- T2：163348 100% 净化 -----------------------------------------
    c = _new_with(163348)
    _set_debuffs(c)
    _cycle["v"] = 0.0
    B._apply_player_damage(c, 0, 10)
    assert not _has_case(c, 1047), c.state["pstatus"]
    assert not _has_case(c, 519), c.state["pstatus"]
    # 非 debuff（1080 月光蝶）保留
    assert _has_case(c, 1080), c.state["pstatus"]
    print("T2 OK：163348 被伤害 → 解除 1047/519，保留 1080")

    # ---- T3：163311 80% 概率 ------------------------------------------
    c = _new_with(163311)
    _set_debuffs(c)
    _cycle["v"] = 0.9          # 90 >= 80 → 不发动
    B._apply_player_damage(c, 0, 10)
    assert _has_case(c, 1047), c.state["pstatus"]
    _cycle["v"] = 0.0
    B._apply_player_damage(c, 0, 10)
    assert not _has_case(c, 1047), c.state["pstatus"]
    print("T3 OK：163311 80% 未命中/命中")

    # ---- T4：0 伤害不触发 ---------------------------------------------
    c = _new_with(163348)
    _set_debuffs(c)
    _cycle["v"] = 0.0
    B._apply_player_damage(c, 0, 0)
    assert _has_case(c, 1047)
    print("T4 OK：0 伤害不触发净化")

    # ---- T5：1632171 100% ---------------------------------------------
    c = _new_with(1632171)
    _set_debuffs(c)
    _cycle["v"] = 0.0
    B._apply_player_damage(c, 0, 10)
    assert not _has_case(c, 1047)
    print("T5 OK：1632171 100% 净化")
finally:
    random.random = _orig_random
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa198）")
