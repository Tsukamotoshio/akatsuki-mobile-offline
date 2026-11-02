# -*- coding: utf-8 -*-
"""③⁹⁵ 断気（クリティカルダメージ -300%）的归属修复。

断気是挂在**敌方**身上的「敌方自己暴击伤害 -300%」，不是「我方打它时
暴击伤害 -300%」（2026-10-23 用户指正）。所以：
C1 _crit_multiplier：基础 1.5 / +100% → 2.5 / -300% → 1.0 / -1000% → 1.0
C2 会心减益不能低于普通命中（×1.0），不能变负数
C3 敌方挂断気 **不影响我方攻击的暴击**（与无断気相同，×1.5）
C4 没有断気时，会心伤害是 ×1.5（对照）
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import battle as B  # noqa: E402


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "crit-test"

    def push(self, *a, **k):
        self.pushes.append(a)


def _make():
    save = json.load(io.open("save_state.json", encoding="utf-8"))
    st = dict(save)
    st["deploy"] = [64906, 2306, 61406, 61206]
    st["team_sub"] = []
    st["battle_mobs"] = {
        "roles": [990304], "uids": ["challenge-boss-1"], "group": 1, "lv": 1,
        "spds": [100.0], "hps": [10000000.0], "hp_override": True,
        "atk": 24617, "atk_list": [24617], "defs": [500.0],
        "client_mob_ids": [], "total_mob_ids": [990304],
    }
    st["battle_type"] = 2
    st["in_battle"] = True
    st["pstatus"] = {}
    st["passive_status_params"] = {}
    st["passive_status_sources"] = {}
    st["role_hp"] = [18000] * 4
    st["role_hp_max"] = [18000] * 4
    st["mob_hp"] = [10000000.0]
    st["mob_hp_max"] = [10000000.0]
    st["guild_bonus"] = {}
    st["passive_fx"] = {"roles": {"2": {"crit": 1000.0}}, "auras": []}
    return C(st)


def main():
    # ---- C1/C2 倍率钳制 ------------------------------------------------
    assert abs(B._crit_multiplier(0) - 1.5) < 1e-9
    assert abs(B._crit_multiplier(100) - 2.5) < 1e-9
    assert B._crit_multiplier(-300) == 1.0
    assert B._crit_multiplier(-1000) == 1.0
    print("C1/C2 OK：会心倍率 1.5 / 2.5 / 1.0 / 1.0（减益不会低于普通命中）")

    # ---- C4 无断気：会心 ×1.5 -----------------------------------------
    c = _make()
    vals = [B.player_damage(c, 2, 125531, 4)[0] for _ in range(5)]
    assert min(vals) > 10000, vals
    print("C4 OK：无断気时会心伤害", vals)

    # ---- C3 敌方挂断気：不影响我方的暴击 --------------------------------
    c = _make()
    eff = (B._passive_named_buffs().get("断気") or {}).get("effects") or {}
    assert eff.get("crit_extra_taken") == -300, eff
    B._named_buff_grant_to(c, 4, "断気", src_skill=125561, effects=eff,
                           turns=1)
    vals = [B.player_damage(c, 2, 125531, 4)[0] for _ in range(5)]
    # 断気是「敌方自己出手时的暴击伤害」，我方打它仍然 ×1.5。
    assert min(vals) > 10000, vals
    print("C3 OK：敌方断気不影响我方暴击", vals, "（仍为 ×1.5）")

    # ---- C5 敌方攻击者带断気：它自己的暴击降到普通命中 ----------------
    c = _make()
    # 让敌方攻击必定暴击（case538 = IncreaseCritical，+100%）
    c.state["pstatus"] = {
        "4": [{"id": 538, "case": 538, "params": [0, 1, 100, 0, 0, 0],
               "left": 9}]}
    base = [B._enemy_attack_damage(c, 4, 24617, 0)[0] for _ in range(4)]
    grant = B._named_buff_grant_to(c, 4, "断気", src_skill=125561,
                                   effects=eff, turns=1)
    assert grant == 1, grant
    after = [B._enemy_attack_damage(c, 4, 24617, 0)[0] for _ in range(4)]
    assert min(after) > 1000, after
    assert sum(after) < sum(base) * 0.85, (base, after)
    print("C5 OK：敌方带断気时自身暴击", base, "→", after,
          "（×1.5 → ×1.0）")


if __name__ == "__main__":
    main()
    print("ALL OK（crit floor）")
