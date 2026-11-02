# -*- coding: utf-8 -*-
"""2026-10-27 用户第 7 条：○セピスの日ドロップUP（instance 124-130）资源 2×。

覆盖：
  D1 战斗掉落的耀晶片 2×（旧实现 6 只怪只给 23×6=138）
  D2 クリアボーナス礼包的耀晶片 2×（section 2012：1400 → 2800）
  D3 非日版本不变（instance 25 / day=False）
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quests as Q          # noqa: E402
Q.persist = lambda conn: None
import battle as B          # noqa: E402
import airship_bonus as AB  # noqa: E402
import dungeon as D         # noqa: E402
import rewards as RW        # noqa: E402

real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))
_orig_gb, _orig_ab = B._gb, AB.apply_battle_bonus
B._gb = lambda conn, key: 0
AB.apply_battle_bonus = lambda conn, exp, sep: (exp, sep)


class C:
    def __init__(self, inst):
        self.state = copy.deepcopy(real)
        self.state.pop("challenge", None)
        self.state["battle_mobs"] = {"roles": [100204] * 6, "lv": 1,
                                     "group": 1, "cls": 0}
        self.state["dungeon_instance"] = int(inst)
        self.state["dungeon_section"] = 2001
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


try:
    base = RW.enemy_sepith(100204)
    print("base enemy_sepith(100204) =", base)

    # D1 普通 vs 日版本
    c_n = C(25)
    out_n = RW.battle_reward(c_n)
    c_d = C(127)
    out_d = RW.battle_reward(c_d)
    sn = {int(k): int(v) for k, v in out_n["sepiths"].items()}
    sd = {int(k): int(v) for k, v in out_d["sepiths"].items()}
    print("normal sepiths:", sn)
    print("day    sepiths:", sd)
    for t, n in sn.items():
        assert sd.get(t) == n * 2, (t, n, sd.get(t))
    exp_n = {t: n * 6 for t, n in base.items()}     # 6 只怪
    assert sn == exp_n, (sn, exp_n)
    assert sd == {t: n * 2 for t, n in exp_n.items()}, sd
    print("D1 OK：日版本战斗耀晶片 = 平时 ×2（%s → %s）" % (sn, sd))

    # D2 クリアボーナス礼包
    _pt, _gj, res_n, _rid = D.explore_clear_bonus(2012)
    _pt2, gj_d, res_d, _rid2 = D.explore_clear_bonus(2012, day=True)
    print("clear bonus normal:", res_n)
    print("clear bonus day   :", res_d)
    for t, n in (res_n or {}).get("currency", {}).items():
        assert int((res_d or {}).get("currency", {}).get(t)) == int(n) * 2
    assert json.loads(gj_d)["currency"] == {
        k: int(v) * 2 for k, v in json.loads(_gj)["currency"].items()}
    print("D2 OK：クリアボーナス耀晶片 ×2（%s → %s）"
          % (res_n["currency"], res_d["currency"]))

    # D3 非日版本不变
    _pt3, _gj3, res_25, _r3 = D.explore_clear_bonus(2001)
    _pt4, _gj4, res_25b, _r4 = D.explore_clear_bonus(2001, day=False)
    assert res_25 == res_25b
    print("D3 OK：非日版本保持原值 %s" % (res_25,))
finally:
    B._gb, AB.apply_battle_bonus = _orig_gb, _orig_ab

print("ALL OK — 日版本资源获取 2×")
