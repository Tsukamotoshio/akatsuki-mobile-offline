# -*- coding: utf-8 -*-
"""wa191：文本被动第三批——文本版微笑 + 行动结束 CP 交换。

- 1322111-1322113「微笑」/2-4ターン，ダメージ+230%
- 1322191-1322193「微笑Ⅱ」/2-4ターン，ダメージ+100/300/500%
- 1322271-1322273「冷血」/2-4ターン，ダメージ+100/350/600%
  （add 里只有 case1；走 _smile_apply 同一通道，AT/CP 由 _SMILE_ATCP）
- 165531/541/570/1655191/1655281 系：行動終了時 味方全体CP+N、敵全体CP-N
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


def _sm(sid):
    return (tbl.get(str(sid)) or {}).get("smile_text") or {}


def _ct(sid):
    return (tbl.get(str(sid)) or {}).get("action_end_cp_trade") or {}


# ---- T1：解析表 ----------------------------------------------------------
assert _sm(1322111) == {"status": 11171, "turns": 2, "dmg": 230}, _sm(1322111)
assert _sm(1322191) == {"status": 12332, "turns": 2, "dmg": 100}, _sm(1322191)
assert _sm(1322193) == {"status": 12332, "turns": 4, "dmg": 500}, _sm(1322193)
assert _sm(1322272) == {"status": 13471, "turns": 3, "dmg": 350}, _sm(1322272)
# add 里已有 1068 的微笑版本不再生成文本条
assert not _sm(1322201) and not _sm(1322121), (_sm(1322201), _sm(1322121))
assert _ct(165541) == {"party": 10, "enemy": 10}, _ct(165541)
assert _ct(165542) == {"party": 20, "enemy": 20}, _ct(165542)
assert _ct(1655193) == {"party": 40, "enemy": 40}, _ct(1655193)
print("T1 OK：smile_text / action_end_cp_trade 解析")

# ---- 公共 ----------------------------------------------------------------
_orig_sids = B._passive_skill_ids


def _new_with(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    return c


def _two_roles(c):
    c.state["deploy"] = [201, 202]
    c.state["role_hp"] = [10000, 10000]
    c.state["role_hp_max"] = [10000, 10000]


try:
    # ---- T2：1322193 文本微笑 → fx/状态/AT+15 CP+30 ---------------------
    c = _new_with(1322193)
    _two_roles(c)
    fx = B._fx_role(c, 0)
    assert int(fx.get("smile_id") or 0) == 12332, fx
    assert int(fx.get("smile_dmg") or 0) == 500, fx
    assert int(fx.get("smile_turns") or 0) == 4, fx
    assert fx.get("smile_on_craft") is True and fx.get("smile_start") is False
    # 手动发动一次，验证 pstatus/状态条目
    c.state["pstatus"] = {}
    n = B._smile_apply(c, 0)
    assert n == 2, n
    info = B._smile_info(c, 0)
    assert info == (12332, 500, 15, 30), info
    assert info == B._smile_info(c, 1)
    print("T2 OK：1322193 文本微笑（Ⅱ/500%/4回合/AT15/CP30）")

    # ---- T3：add 版微笑不被文本覆盖（1322201 = 100%/2回合） -----------
    c = _new_with(1322201)
    _two_roles(c)
    fx = B._fx_role(c, 0)
    assert int(fx.get("smile_id") or 0) == 12332, fx
    assert int(fx.get("smile_dmg") or 0) == 100, fx
    assert int(fx.get("smile_turns") or 0) == 2, fx
    assert fx.get("smile_start") is True, fx
    print("T3 OK：add 版微笑保持战斗开始语义，未被文本条覆盖")

    # ---- T4：165541 行动结束 CP 交换 -----------------------------------
    c = _new_with(165541)
    _two_roles(c)
    efo = B.enemy_first_order(c)
    c.state["cp"] = {0: 100, 1: 100, efo: 50}
    B._passive_text_action_end(c, 0)
    cp = c.state["cp"]
    assert int(cp.get(0)) == 110, cp
    assert int(cp.get(1)) == 110, cp
    assert int(cp.get(efo)) == 40, cp
    print("T4 OK：165541 行动结束 味方CP+10 / 敌CP-10")

    # ---- T5：1655193 40/40 ---------------------------------------------
    c = _new_with(1655193)
    _two_roles(c)
    efo = B.enemy_first_order(c)
    c.state["cp"] = {0: 100, 1: 100, efo: 50}
    B._passive_text_action_end(c, 0)
    cp = c.state["cp"]
    assert int(cp.get(0)) == 140 and int(cp.get(1)) == 140, cp
    assert int(cp.get(efo)) == 10, cp
    print("T5 OK：1655193 行动结束 味方CP+40 / 敌CP-40")

    # ---- T6：死亡队员不获得 CP ------------------------------------------
    c = _new_with(165541)
    _two_roles(c)
    efo = B.enemy_first_order(c)
    c.state["role_hp"][1] = 0
    c.state["cp"] = {0: 100, 1: 100, efo: 50}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"].get(1)) == 100
    assert int(c.state["cp"].get(0)) == 110
    print("T6 OK：死亡队员不吃行动结束 CP 交换")
finally:
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa191）")
