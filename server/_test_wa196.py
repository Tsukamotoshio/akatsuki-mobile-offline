# -*- coding: utf-8 -*-
"""wa196：文本被动第八批——指定技能使用时敌全体 CP 减少。

1286191/2/3：使用「ゼロ・フィールド」时，敌全体 CP-50/75/100
1286271/2/3：使用「ゼロ・フィールド(・改)」时，敌全体 CP-50/75/100
按技能**名字**精确匹配（128681 ゼロ・フィールド / 1286241 ゼロ・フィールド・改）。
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

tbl = B._passive_text_effects()


def _u(sid):
    return (tbl.get(str(sid)) or {}).get("on_use_enemy_cp") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _u(1286191) == {"skill": "ゼロ・フィールド", "enemy_cp": 50}, _u(1286191)
assert _u(1286192)["enemy_cp"] == 75
assert _u(1286193)["enemy_cp"] == 100
assert _u(1286271) == {"skill": "ゼロ・フィールド・改",
                       "enemy_cp": 50}, _u(1286271)
assert _u(1286272)["enemy_cp"] == 75
assert _u(1286273)["enemy_cp"] == 100
print("T1 OK：on_use_enemy_cp 解析")

# 技能名解析确认
assert B._battle_skill_name(128681) == "ゼロ・フィールド", \
    B._battle_skill_name(128681)
assert B._battle_skill_name(1286241) == "ゼロ・フィールド・改", \
    B._battle_skill_name(1286241)

_orig_sids = B._passive_skill_ids


def _new_with(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    return c


try:
    # ---- T2：1286191 + ゼロ・フィールド → CP-50 -----------------------
    c = _new_with(1286191)
    efo = B.enemy_first_order(c)
    c.state["cp"] = {efo: 100}
    n = B._text_on_use_enemy_cp(c, 0, 128681)
    assert n == 50, n
    assert int(c.state["cp"].get(efo)) == 50, c.state["cp"]
    print("T2 OK：1286191 ゼロ・フィールド → 敌CP 100→50")

    # ---- T3：名字不完全一致（Ⅱ）不触发 --------------------------------
    c = _new_with(1286191)
    efo = B.enemy_first_order(c)
    c.state["cp"] = {efo: 100}
    n = B._text_on_use_enemy_cp(c, 0, 128682)      # ゼロ・フィールド Ⅱ
    assert n == 0, n
    assert int(c.state["cp"].get(efo)) == 100, c.state["cp"]
    print("T3 OK：ゼロ・フィールド Ⅱ 不触发（名字精确匹配）")

    # ---- T4：1286193 CP-100 -------------------------------------------
    c = _new_with(1286193)
    efo = B.enemy_first_order(c)
    c.state["cp"] = {efo: 100}
    assert B._text_on_use_enemy_cp(c, 0, 128681) == 100
    assert int(c.state["cp"].get(efo)) == 0, c.state["cp"]
    print("T4 OK：1286193 → 敌CP 100→0")

    # ---- T5：1286271 + ゼロ・フィールド・改 → CP-50 -------------------
    c = _new_with(1286271)
    efo = B.enemy_first_order(c)
    c.state["cp"] = {efo: 100}
    assert B._text_on_use_enemy_cp(c, 0, 1286241) == 50
    assert int(c.state["cp"].get(efo)) == 50, c.state["cp"]
    print("T5 OK：1286271 ゼロ・フィールド・改 → 敌CP 100→50")

    # ---- T6：没有该字段的技能不触发 -----------------------------------
    c = _new_with(163348)
    efo = B.enemy_first_order(c)
    c.state["cp"] = {efo: 100}
    assert B._text_on_use_enemy_cp(c, 0, 128681) == 0
    assert int(c.state["cp"].get(efo)) == 100
    print("T6 OK：无 on_use_enemy_cp 的技能不触发")
finally:
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa196）")
