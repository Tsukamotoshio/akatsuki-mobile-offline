# -*- coding: utf-8 -*-
"""case 1078 立即固定伤害 + 即死/戦闘不能回避 自测（wa153）。

D1 敌方目标：11162 [6,5000] = STR×50，命中当下立即扣 50000
D2 12298 [6,10000] = STR×100，致命时触发戦闘不能回避 → HP 停 1
D3 即死被戦闘不能回避 → HP 停 1、伤害补差、计入 survived_targets
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B  # noqa: E402


class C:
    def __init__(self, role, hp=100000.0):
        self.state = {
            "deploy": [62112], "team_sub": [],
            "battle_mobs": {"roles": [role], "group": 1, "lv": 1,
                            "uids": ["e1"]},
            "role_hp": [1000, hp], "role_hp_max": [1000, hp],
            "mob_hp": [hp],
        }
        self.pushes = []
        self.addr = "test"

    def push(self, *a, **k):
        self.pushes.append((a, k))


B._player_combat_attr = lambda conn, order, attr: 1000

# D1 STR×50 immediate
c = C(800672, 100000.0)
hps, hp_after, dmg_float = [100000.0], {}, {}
surv = set()
applied = B._fixed_damage_1078(c, 0, 1, [6, 5000], 1322144,
                               hps, hp_after, dmg_float, surv)
assert applied == 50000, applied
assert hps == [50000.0], hps
assert hp_after[1] == 50000 and dmg_float[1] == -50000, (hp_after, dmg_float)
assert not surv, surv
print("D1 OK：1078 [6,5000] 立即 50000 伤害（HP 100000→50000，并进主伤害合计）")

# D2 STR×100 lethal → survive (role 201 has 戦闘不能回避)
c = C(201, 50000.0)
hps, hp_after, dmg_float = [50000.0], {}, {}
surv = set()
applied = B._fixed_damage_1078(c, 0, 1, [6, 10000], 1322144,
                               hps, hp_after, dmg_float, surv)
assert hps == [1.0], hps
assert applied == 49999, applied
assert 1 in surv, surv
assert hp_after[1] == 1, hp_after
print("D2 OK：1078 [6,10000] 致命 → 戦闘不能回避，HP 停 1（伤害 %d）"
      % applied)

# D3 instant death blocked by survive -> HP unchanged (not 1)
c = C(201, 50000.0)
hps, hp_after, dmg_float = [50000.0], {1: 50000.0}, {1: 0}
surv = set()
ok = B._instakill_survive(c, 1, hps, hp_after, dmg_float, surv)
assert ok is True
assert hps == [50000.0] and hp_after[1] == 50000, (hps, hp_after)
assert dmg_float[1] == 0, dmg_float
assert 1 in surv, surv
print("D3 OK：即死被戦闘不能回避 → HP 保持 50000（只无效即死，不是伤害）")

# D4 实战链路：爆雷符・SPⅣ（1322144）打 role 201（有戦闘不能回避）
#    即死被回避 → 1078 固定伤害立即结算 → 護るべき絆 連撃 6 Hit 立即结算；
#    全程不挂 case1078 的 6 回合状态。
import io
import json
import random

import battle_log as BL
import quests as Q

Q.persist = lambda conn: None


class FC:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = FC({"deploy": [62112], "team_sub": [], "craft_swap": {}})
B.run_auto_battle(c, {"roles": [201], "uids": ["e201"], "group": 1,
                      "lv": 1, "spds": [16.0], "hps": [10000000.0],
                      "atk": [9301], "atk_list": [9301]})
c.state["role_hp"] = [100000]
c.state["role_hp_max"] = [100000]
fx = B._fx_role(c, 0)
assert fx.get("rengeki"), "前置：62112 应解析出護るべき絆連撃"
B._quest_arts_only = lambda conn: False
B._status_resisted = lambda *a: False
B._instakill_chance = lambda *a: 1.0
random.random = lambda: 0.0
ok = B.on_player_attack(
    c, [json.dumps([1]), json.dumps([2]), json.dumps(1322144),
        json.dumps({"x": 7, "y": 4})], False)
assert ok, "on_player_attack 返回 False"
pst = (c.state.get("pstatus") or {}).get("1") or []
assert not any(int(it.get("case") or 0) == 1078 for it in pst), pst
assert c.state["mob_hp"][0] > 0, c.state["mob_hp"]
lines = []
with io.open(BL.LOG_FILE, encoding="utf-8") as f:
    for ln in f:
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        lines.append(rec.get("text") or "")
text = "\n".join(lines)
assert "固定伤害" in text, text[-2000:]
assert "連撃" in text and "6/6 Hit" in text, text[-3000:]
print("D4 OK：爆雷符SPⅣ → 即死被回避 → 1078 立即 50000 → 連撃 6/6 立即")
print("ALL OK（D1-D4）")
