# -*- coding: utf-8 -*-
"""③⁸⁷ HP阈值 / 回避成功 / カウンター 触发。

T1 鋼の聖女 HP≥90% → 戦闘不能回避6；跌破→0；回满→再獲得
T2 鋼の聖女・甲 HP=100% → 1回（99%→0）
T3 142514 回避成功 → 全队狂気 + 自身傀の領域
T4 161732 回避時 → 解除异常 + AT+30
T5 160551 回避成功 → 全队旋風・EX + 戦闘不能回避6 + 風の領域
T6 163111 回避成功 → 風の守護/5t
T7 報復（123241）→ 反击时 crit +5（临时，结束后恢复）
T8 _apply_player_damage 后 HP 阈值自动更新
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
orig_pdmg = B.player_damage


def _new(skills, hp=(1000, 1000), two=False):
    B._passive_skill_ids = lambda conn, r: [int(x) for x in skills]
    c = SA._setup(201)
    if two:
        c.state["deploy"] = [201, 202]
        c.state["role_hp"] = [hp[0], hp[1]]
        c.state["role_hp_max"] = [hp[0], hp[1]]
        c.state["role_hp_base_max"] = [hp[0], hp[1]]
    else:
        c.state["deploy"] = [201]
        c.state["role_hp"] = [hp[0]]
        c.state["role_hp_max"] = [hp[0]]
        c.state["role_hp_base_max"] = [hp[0]]
    c.state["guild_bonus"] = {}
    c.state["in_battle"] = True
    c.state["battle_start_attr_done"] = True
    SA._inject(c)
    return c


try:
    # ---- T1：鋼の聖女 ---------------------------------------------------
    c = _new([132871], hp=(1000, 1000))
    fx = B._fx_role(c, 0)
    assert int(fx.get("survive_left") or 0) == 0, fx  # add 1058 已被排除
    B._passive_hp_conditions(c, 0)
    assert int(fx.get("text_survive_left") or 0) == 6, fx
    c.state["role_hp"][0] = 800
    B._passive_hp_conditions(c, 0)
    assert int(fx.get("text_survive_left") or 0) == 0, fx
    c.state["role_hp"][0] = 950
    B._passive_hp_conditions(c, 0)
    assert int(fx.get("text_survive_left") or 0) == 6, fx
    print("T1 OK：鋼の聖女 HP≥90% → survive 6 / 跌破解除 / 回升再獲得")

    # ---- T2：鋼の聖女・甲 ----------------------------------------------
    c = _new([132905], hp=(1000, 1000))
    fx = B._fx_role(c, 0)
    B._passive_hp_conditions(c, 0)
    assert int(fx.get("text_survive_left") or 0) == 1, fx
    c.state["role_hp"][0] = 999
    B._passive_hp_conditions(c, 0)
    assert int(fx.get("text_survive_left") or 0) == 0, fx
    c.state["role_hp"][0] = 1000
    B._passive_hp_conditions(c, 0)
    assert int(fx.get("text_survive_left") or 0) == 1, fx
    print("T2 OK：鋼の聖女・甲 HP=100% → survive 1（99% 解除、回满再獲得）")

    # ---- T3：142514 回避 → 狂気 + 傀の領域 ------------------------------
    c = _new([142514], two=True)
    B._passive_on_evade(c, 0, B.enemy_first_order(c))
    for o in (0, 1):
        keys = [b.get("key") for b in
                (B._fx_role(c, o).get("named_buffs") or [])]
        assert "狂気" in keys, (o, keys)
    # 傀の領域 = 被动 event23 盾（add 13089-13092），不是文本盾
    shields = B._fx_role(c, 0).get("shields") or []
    assert any(int(sh.get("add") or 0) in B._KYOKI_SHIELD_ADDS
               and int(sh.get("left") or 0) == 6 for sh in shields), shields
    print("T3 OK：142514 回避成功 → 全队狂気、自身傀の領域 6回/3t")

    # ---- T4：161732 回避 → 解除异常 + AT+30 -----------------------------
    c = _new([161732], two=False)
    uid = B._unit_uid(c, 0)
    c.state["pstatus"] = {"0": [{"id": 106, "case": 1043,
                                 "params": [3, 50, 0, 0, 0, 0], "left": 3}]}
    c.state["atb"] = [[0, 10, 100], [1, 10, 50]]
    B._passive_on_evade(c, 0, B.enemy_first_order(c))
    assert not (c.state.get("pstatus") or {}).get("0"), c.state["pstatus"]
    assert int(c.state["atb"][0][2]) < 100, c.state["atb"]
    print("T4 OK：161732 回避成功 → 解除异常 + AT+30")

    # ---- T5：160551 回避 → 旋風・EX + survive + 風の領域 ----------------
    c = _new([160551], two=True)
    B._passive_on_evade(c, 0, B.enemy_first_order(c))
    for o in (0, 1):
        keys = [b.get("key") for b in
                (B._fx_role(c, o).get("named_buffs") or [])]
        assert "旋風・EX" in keys, (o, keys)
        assert int(B._fx_role(c, o).get("text_survive_left") or 0) >= 6
        sh = B._fx_role(c, o).get("shields") or []
        assert any(x.get("text") == "風の領域" for x in sh), sh
    print("T5 OK：160551 回避成功 → 全队旋風・EX/1t + survive6 + 風の領域")

    # ---- T6：163111 回避 → 風の守護 -------------------------------------
    c = _new([163111], two=False)
    B._passive_on_evade(c, 0, B.enemy_first_order(c))
    keys = [b.get("key") for b in
            (B._fx_role(c, 0).get("named_buffs") or [])]
    assert "風の守護" in keys, keys
    agg = B._named_buff_agg(c, 0)
    assert float(agg["attr_pct"].get(26, 0)) == 10, agg
    print("T6 OK：163111 回避成功 → 風の守護/5t（被伤-10、回避+5）")

    # ---- T7：報復（反击 crit+5） ---------------------------------------
    c = _new([123241], two=False)
    fx = B._fx_role(c, 0)
    assert float(fx.get("counter_crit") or 0) == 5, fx
    cap = {}

    def _fake_pd(conn, po, atk, tgt):
        cap["crit"] = float(B._fx_role(conn, po).get("crit") or 0)
        return 1, False, 0

    B.player_damage = _fake_pd
    try:
        B._counter_player_damage(c, 0, B.enemy_first_order(c), 8496)
    finally:
        B.player_damage = orig_pdmg
    assert cap["crit"] == 5, cap
    assert float(B._fx_role(c, 0).get("crit") or 0) == 0
    print("T7 OK：報復 反击时 crit+5（临时生效后恢复）")

    # ---- T8：_apply_player_damage 后阈值自动更新 ------------------------
    c = _new([132871], hp=(1000, 1000))
    fx = B._fx_role(c, 0)
    fx["shields"] = []          # 132871 自带被动盾，先清掉以测试 HP 阈值
    B._passive_hp_conditions(c, 0)
    assert int(fx.get("text_survive_left") or 0) == 6
    B._apply_player_damage(c, 0, 300, reacquire=False)
    assert c.state["role_hp"][0] == 700, c.state["role_hp"]
    assert int(fx.get("text_survive_left") or 0) == 0, fx
    print("T8 OK：受伤跌破 90% → 戦闘不能回避自动解除")
finally:
    B._passive_skill_ids = orig_sids
    B.player_damage = orig_pdmg

print("ALL OK（passive triggers）")
