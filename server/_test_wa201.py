# -*- coding: utf-8 -*-
"""wa201：battle_start 具名 buff 与 add 状态对账后的差值发放。

- 咆哮/狂喜乱舞：add 只有会心率，补会心伤害+100%。
- 旋風・EX/SP/極：add 只有 case1，补回避追加率+25、会心伤害+100%。
- 旋風・改：补回避追加率+25、会心伤害+140%。
- 風の導き：补行動終了時 CP+30。
- 天声/冷血/鉄騎/大合奏 等 add 已覆盖或不适合整份发放 → 不补。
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

nb = B._passive_named_buffs()

# ---- T1：差值表 ---------------------------------------------------------
assert nb["咆哮"]["battle_start_effects"] == {"crit_extra": 100}, \
    nb["咆哮"].get("battle_start_effects")
assert nb["狂喜乱舞"]["battle_start_effects"] == {"crit_extra": 100}
assert nb["旋風・EX"]["battle_start_effects"] == {
    "attr_pct": {"18": 25}, "crit_extra": 100}
assert nb["旋風・SP"]["battle_start_effects"] == {
    "attr_pct": {"18": 25}, "crit_extra": 100}
assert nb["旋風・極"]["battle_start_effects"] == {
    "attr_pct": {"18": 25}, "crit_extra": 100}
assert nb["旋風・改"]["battle_start_effects"] == {
    "attr_pct": {"18": 25}, "crit_extra": 140}
assert nb["風の導き"]["battle_start_effects"] == {"action_end_cp": 30}
# add 已覆盖 / 需要特殊条件：不能整份发
for _k in ("天声", "天声Ⅱ", "冷血", "微笑Ⅱ", "ゼロの駆使",
           "鉄騎", "鉄騎・甲", "大合奏", "蒼の深淵"):
    assert "battle_start_effects" not in nb[_k], _k
print("T1 OK：battle_start 差值表（7 个补发 / 其余不补）")

_orig_sids = B._passive_skill_ids


def _new_with(sid, two=False):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    if two:
        c.state["deploy"] = [201, 202]
        c.state["role_hp"] = [10000, 10000]
        c.state["role_hp_max"] = [10000, 10000]
    else:
        c.state["deploy"] = [201]
        c.state["role_hp"] = [10000]
        c.state["role_hp_max"] = [10000]
    SA._inject(c)
    return c


def _buff(c, order, key):
    return next((b for b in (B._fx_role(c, order).get("named_buffs") or [])
                 if b.get("key") == key), None)


try:
    # ---- T2：咆哮 → 只发会心伤害 100（不重复 add 的会心率/STR） --------
    c = _new_with(1340251)
    ent = _buff(c, 0, "咆哮")
    assert ent is not None, (B._fx_role(c, 0).get("named_buffs"))
    assert ent["effects"] == {"crit_extra": 100}, ent
    agg = B._named_buff_agg(c, 0)
    assert agg["crit_extra"] == 100, agg
    assert not agg["attr_pct"] and not agg["dmg_rows"], agg
    assert B._observe_values(c, 0)["crit_extra"] >= 150
    # 再调一次不应叠成两条
    B._named_buff_battle_start(c)
    assert len([b for b in (B._fx_role(c, 0).get("named_buffs") or [])
                if b.get("key") == "咆哮"]) == 1
    print("T2 OK：咆哮 只补会心伤害+100，重复初始化不叠加")

    # ---- T3：天声（add 已覆盖）不授予 --------------------------------
    c = _new_with(163481)
    assert _buff(c, 0, "天声") is None
    assert B._named_buff_agg(c, 0)["crit_extra"] == 0
    print("T3 OK：天声 add 已覆盖 → 不再发具名 buff")

    # ---- T4：旋風・EX 全队补回避/会心伤害，不重复 survive ------------
    c = _new_with(160551, two=True)
    for o in (0, 1):
        ent = _buff(c, o, "旋風・EX")
        assert ent is not None, (o, B._fx_role(c, o).get("named_buffs"))
        assert ent["effects"] == {"attr_pct": {"18": 25},
                                  "crit_extra": 100}, ent
        assert "survive" not in ent["effects"], ent
        agg = B._named_buff_agg(c, o)
        assert agg["attr_pct"].get(18) == 25, agg
        assert agg["crit_extra"] == 100, agg
    print("T4 OK：旋風・EX 全队 回避追加+25/会心伤害+100（survive 不双计）")

    # ---- T5：風の導き → 行动结束 CP+30 -------------------------------
    c = _new_with(163111)
    ent = _buff(c, 0, "風の導き")
    assert ent is not None
    assert ent["effects"] == {"action_end_cp": 30}, ent
    c.state["cp"] = {0: 0}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"].get(0) or 0) == 30, c.state["cp"]
    print("T5 OK：風の導き 行动结束 CP+30")

    # ---- T6：鉄騎 add 已覆盖，不额外补会心伤害 ------------------------
    c = _new_with(132881)
    assert _buff(c, 0, "鉄騎") is None
    assert float(B._fx_role(c, 0).get("crit_extra") or 0) == 200, \
        B._fx_role(c, 0).get("crit_extra")
    print("T6 OK：鉄騎 只保留 add 的会心伤害+200（45% 追击不误补）")

    # ---- T7：大合奏（指定アーツ限定）不整份发放 -----------------------
    c = _new_with(162501)
    assert _buff(c, 0, "大合奏") is None
    print("T7 OK：大合奏 需要指定アーツ条件 → 不整份发放")
finally:
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa201）")
