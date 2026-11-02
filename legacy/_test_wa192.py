# -*- coding: utf-8 -*-
"""wa192：文本被动第四批——伤害时 CP/AT + 常驻数值。

- 163311-3 / 163348-50：add 只有 case1。
  文本 1：敵にダメージを与えると CP+10 / AT+5
  文本 2：クリティカルダメージ+50/70%、攻撃クラフトダメージ+50/70%
  文本 3：被ダメージ-10/25%（→ RoleAttribute 26 最终减伤率）
- 12280 / 142511-4：文本「攻撃クラフトダメージ+100/200/300%」，add 无 1068。
- 授予块内的数值（161271 傀儡の守護、162081 改造オーブメント、1322121 微笑）
  不再被当成常驻被动。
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


def _ts(sid):
    return (tbl.get(str(sid)) or {}).get("text_stats") or {}


def _od(sid):
    return (tbl.get(str(sid)) or {}).get("on_damage_cp_at") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _od(163311) == {"cp": 10, "at": 5}, _od(163311)
assert _od(163348) == {"cp": 10, "at": 5}, _od(163348)
assert _ts(163311) == {"crit_extra": 50, "dmg_rows": [[0, 2, 50, 50]],
                       "attr_pct": {"26": 10}}, _ts(163311)
assert _ts(163348) == {"crit_extra": 70, "dmg_rows": [[0, 2, 70, 70]],
                       "attr_pct": {"26": 25}}, _ts(163348)
assert _ts(12280) == {"dmg_rows": [[0, 2, 100, 100]]}, _ts(12280)
assert _ts(142513) == {"dmg_rows": [[0, 2, 300, 300]]}, _ts(142513)
# 授予块内容 / add 已有数值 → 不生成
for _sid in (161271, 162081, 1322121, 1322201):
    assert not _ts(_sid) and not _od(_sid), (_sid, _ts(_sid), _od(_sid))
print("T1 OK：on_damage_cp_at / text_stats 解析与护栏")

# ---- 公共 ---------------------------------------------------------------
_orig_sids = B._passive_skill_ids


def _new_with(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    return c


def _auto_ready(c):
    c.state["deploy"] = [201]
    c.state["role_hp"] = [10000]
    c.state["role_hp_max"] = [10000]
    c.state["cp"] = {0: 100}
    c.state["pstatus"] = {}
    efo = B.enemy_first_order(c)
    c.state["atb"] = [[0, 100, 0, 0], [efo, 10, 90, 1]]
    # wa264 起自动战斗「先走位、射程内才打」：把 Order0 放到敌人相邻格，
    # 否则远距离回合只走位、不造成伤害（本用例测的是命中后的被动）。
    _ep = B._enemy_pos(c, efo)
    c.state["player_pos_by_order"] = {"0": (_ep[0], max(0, _ep[1] - 1))}


class _Wrap:
    def __init__(self):
        self.at_shift = None

    def __call__(self, conn, *a, **kw):
        self.at_shift = kw.get("at_shift")
        return _orig_push(conn, *a, **kw)


try:
    # ---- T2：163348 → fx / 属性 / 观察面板 ------------------------------
    c = _new_with(163348)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [10000]
    c.state["role_hp_max"] = [10000]
    fx = B._fx_role(c, 0)
    assert float(fx.get("crit_extra") or 0) == 70, fx
    assert [0, 2, 70.0, 70.0] in (fx.get("dmg_by_skill_type") or []), fx
    assert int((fx.get("text_attr_pct") or {}).get(26) or 0) == 25, fx
    assert int(fx.get("on_damage_cp") or 0) == 10
    assert int(fx.get("on_damage_at") or 0) == 5
    flat, pct = B._attr_mods(c, 0)
    assert float(pct.get(26) or 0) == 25, (flat, pct)
    obs = B._observe_values(c, 0)
    assert obs["crit_extra"] >= 120, obs      # 50 基础 + 70
    assert obs["dmg"] >= 70, obs
    print("T2 OK：163348 fx/减伤 26/观察面板")

    # ---- T3：自动攻击 → CP+10（命中）+10（文本）/ AT+5 ----------------
    c = _new_with(163348)
    _auto_ready(c)
    w = _Wrap()
    _orig_push = B.push_action
    B.push_action = w
    try:
        ok = B.on_action_request(c, [1])
    finally:
        B.push_action = _orig_push
    assert ok
    assert int(c.state["cp"][0]) == 120, c.state["cp"]
    assert w.at_shift == 5, w.at_shift
    print("T3 OK：自动攻击 文本 CP+10 / AT+5（最终 CP 120）")

    # ---- T4：手动攻击 → 同样 CP/AT ------------------------------------
    c = _new_with(163348)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [10000]
    c.state["role_hp_max"] = [10000]
    c.state["cp"] = {0: 100}
    _tgt = B.enemy_first_order(c)
    strs = [json.dumps([1]), json.dumps([_tgt + 1]), json.dumps(8012),
            json.dumps({"x": 7, "y": 4})]
    w = _Wrap()
    _orig_push = B.push_action
    B.push_action = w
    try:
        ok = B.on_player_attack(c, strs, False)
    finally:
        B.push_action = _orig_push
    assert ok
    assert int(c.state["cp"][0]) == 120, c.state["cp"]
    assert w.at_shift == 5, w.at_shift
    print("T4 OK：手动普攻 文本 CP+10 / AT+5")

    # ---- T5：163311 数值较 163348 小 -----------------------------------
    c = _new_with(163311)
    c.state["deploy"] = [201]
    c.state["role_hp"] = [10000]
    c.state["role_hp_max"] = [10000]
    fx = B._fx_role(c, 0)
    assert float(fx.get("crit_extra") or 0) == 50, fx
    assert int((fx.get("text_attr_pct") or {}).get(26) or 0) == 10, fx
    print("T5 OK：163311 会心伤害+50 / 减伤10%")
finally:
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa192）")
