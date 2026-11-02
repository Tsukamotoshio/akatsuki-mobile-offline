# -*- coding: utf-8 -*-
"""wa199：具名 buff 数值表 + 傀儡の守護 / 白銀の守護。

- 傀儡の守護：攻击战技造成伤害或受到伤害时 40%，1 回合；
  被伤害-50%、攻击战技伤害+50%、与/被伤害时 CP+3。
- 白銀の守護・EX/極：使用对应 S 技时给队友，6/4 回合；
  会心伤害+100%、伤害+100%、被伤害-50%。
- 狂気：主要内容是隐身/追击/领域贯通，暂无数值可建模；
  不能被误当成 “伤害+100%”。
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

nb = B._passive_named_buffs()

# ---- T1：表 -------------------------------------------------------------
assert nb["傀儡の守護"]["trigger"] == "on_damage_or_hurt"
assert nb["傀儡の守護"]["chance"] == 40
assert nb["傀儡の守護"]["turns"] == 1
assert nb["傀儡の守護"]["effects"] == {
    "attr_pct": {"26": 50}, "dmg_rows": [[0, 2, 50, 50]],
    "on_damage_cp": 3, "on_hurt_cp": 3}, nb["傀儡の守護"]["effects"]
assert nb["白銀の守護・EX"]["target"] == "party"
assert nb["白銀の守護・EX"]["turns"] == 6
assert nb["白銀の守護・EX"]["effects"]["crit_extra"] == 100
assert nb["白銀の守護・EX"]["effects"]["dmg_pct"] == 100
assert nb["白銀の守護・EX"]["effects"]["attr_pct"]["26"] == 50
# 狂気的潜伏/追击/领域贯通是另一套；不能把文本里的“伤害+100%”
# 误收成狂気本体的 dmg_pct（本体数值在 wa202 单独建模）。
assert "狂気" in nb, nb.get("狂気")
assert "dmg_pct" not in nb["狂気"]["effects"], nb["狂気"]
print("T1 OK：具名 buff 表（傀儡の守護/白銀の守護・EX）")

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


def _two(c):
    c.state["deploy"] = [201, 202]
    c.state["role_hp"] = [10000, 10000]
    c.state["role_hp_max"] = [10000, 10000]


try:
    # ---- T2：傀儡の守護授予/聚合 --------------------------------------
    c = _new_with(161271)
    _cycle["v"] = 0.0
    B._named_buff_trigger(c, 0, "on_damage_or_hurt", 8012)
    lst = B._fx_role(c, 0).get("named_buffs") or []
    assert any(b.get("key") == "傀儡の守護" for b in lst), lst
    agg = B._named_buff_agg(c, 0)
    assert agg["attr_pct"].get(26) == 50, agg
    assert [0, 2, 50.0, 50.0] in agg["dmg_rows"], agg
    assert agg["on_damage_cp"] == 3 and agg["on_hurt_cp"] == 3, agg
    flat, pct = B._attr_mods(c, 0)
    assert float(pct.get(26) or 0) >= 50, (flat, pct)
    print("T2 OK：傀儡の守護 授予 + 聚合（减伤50/战技+50/CP3）")

    # ---- T3：40% 概率未命中 -------------------------------------------
    c = _new_with(161271)
    _cycle["v"] = 0.9
    B._named_buff_trigger(c, 0, "on_damage_or_hurt", 8012)
    assert not (B._fx_role(c, 0).get("named_buffs") or [])
    print("T3 OK：傀儡の守護 40% 未命中不授予")

    # ---- T4：白銀の守護・EX 全队 6 回合 -------------------------------
    c = _new_with(163379)
    _two(c)
    _cycle["v"] = 0.0
    B._named_buff_trigger(c, 0, "on_craft", 163358)
    for o in (0, 1):
        lst = B._fx_role(c, o).get("named_buffs") or []
        ent = next((b for b in lst if b.get("key") == "白銀の守護・EX"), None)
        assert ent is not None, (o, lst)
        assert int(ent["turns"]) == 6, ent
        agg = B._named_buff_agg(c, o)
        assert agg["crit_extra"] == 100, agg
        assert agg["dmg_pct"] == 100, agg
        assert agg["attr_pct"].get(26) == 50, agg
    obs = B._observe_values(c, 0)
    assert obs["crit_extra"] >= 150, obs      # 50 基础 + 100
    assert obs["dmg"] >= 100, obs
    print("T4 OK：白銀の守護・EX 全队 6 回合（会心+100/伤害+100/减伤50）")

    # ---- T5：实际伤害提升（白銀 伤害+100） ----------------------------
    _orig_uniform = random.uniform
    random.uniform = lambda a, b: 1.0
    try:
        c = _new_with(163379)
        c.state["deploy"] = [201]
        c.state["role_hp"] = [10000]
        c.state["role_hp_max"] = [10000]
        efo = B.enemy_first_order(c)
        _cycle["v"] = 0.99          # 不随机暴击
        base, _, _ = B.player_damage(c, 0, 8012, efo)
        B._named_buff_grant(c, 0, "白銀の守護・EX", src_skill=163379)
        buffed, _, _ = B.player_damage(c, 0, 8012, efo)
        assert buffed > base, (base, buffed)
        print("T5 OK：白銀の守護 实际伤害 %d → %d（+100%%）"
              % (base, buffed))
    finally:
        random.uniform = _orig_uniform

    # ---- T6：行动结束回卷到期（队友独立计时） --------------------------
    c = _new_with(163379)
    _two(c)
    B._named_buff_grant(c, 0, "白銀の守護・EX", src_skill=163379)
    for _ in range(6):
        B._named_buff_tick(c, 0)
    assert not [b for b in (B._fx_role(c, 0).get("named_buffs") or [])
                if b.get("key") == "白銀の守護・EX"]
    assert [b for b in (B._fx_role(c, 1).get("named_buffs") or [])
            if b.get("key") == "白銀の守護・EX"]
    print("T6 OK：具名 buff 按持有者行动结束回卷到期（队友独立）")

    # ---- T7：技能名不匹配不授予 ---------------------------------------
    c = _new_with(163379)
    _two(c)
    B._named_buff_trigger(c, 0, "on_craft", 128681)
    assert not (B._fx_role(c, 0).get("named_buffs") or [])
    print("T7 OK：技能名不匹配不授予白銀の守護")
finally:
    random.random = _orig_random
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa199）")
