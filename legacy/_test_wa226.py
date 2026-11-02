# -*- coding: utf-8 -*-
"""wa226 自测：泰斗流奥義皆伝 第1条（戦闘不能回避3回）与第5条
（クリティカルダメージ+100%）也铺到全队。

  L1 aura：crit_extra=100 记在 aura；_fx_party_at 对每个味方都含这 100。
  L2 survive：4 个味方的 fx 都有 survive_cap/left=3、survive_add=11751
     （图标由 passive_inject 本来就挂全队，计数现在也全队）。
  L3 致死伤害：队友（ノエル Order1）被打到 0 → 戦闘不能回避发动，
     HP 停 1、计数 3→2。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)
import battle as B
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.addr = "test-wa226"
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


with open("save_state.json", encoding="utf-8") as f:
    d = json.load(f)
d["deploy"] = [64905, 61205, 61405, 2305]
c = FakeConn(d)
spec = {"roles": [990305], "uids": ["t-990305"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [50000.0], "atk": [9301],
        "atk_list": [9301]}
B.run_auto_battle(c, spec)
n = len(B.player_starter_roles(c))
c.state["role_hp"] = [5000] * (n + 1)
c.state["role_hp_max"] = [5000] * (n + 1)
c.state["cp"] = {o: 100 for o in range(n + 1)}
c.state["in_battle"] = True

# ---- L1：效果 5 クリティカルダメージ+100% → 全队 -----------------------
a = next((x for x in (c.state.get("passive_fx") or {}).get("auras") or []
          if int(x.get("crit_extra") or 0) >= 100), None)
assert a is not None, [x.get("crit_extra") for x in
                       (c.state.get("passive_fx") or {}).get("auras") or []]
assert int(a.get("crit_extra") or 0) == 100, a
for o in range(n):
    pt = B._fx_party_at(c, o)
    assert float(pt.get("crit_extra") or 0) >= 100, (o, pt.get("crit_extra"))
print("L1 OK：aura crit_extra=100（order %s）→ 全队 %s 人可见"
      % (a.get("order"), n))

# ---- L2：效果 1 戦闘不能回避3回 → 每个味方一份 -------------------------
for o in range(n):
    fx = B._fx_role(c, o)
    cap = int(fx.get("survive_cap") or 0)
    left = int(fx.get("survive_left") or 0)
    add = int(fx.get("survive_add") or 0)
    assert cap >= 3 and left >= 3, (o, cap, left)
    assert add, (o, add)       # 自带其他 1058 图标的角色保留自己的 add
# ノエル（Order1）本身没有 1058 → 从キリカ aura 复制到 11751
_fx1 = B._fx_role(c, 1)
assert int(_fx1.get("survive_add") or 0) == 11751, _fx1.get("survive_add")
print("L2 OK：全队 survive_cap/left≥3（Order1 来自 aura 11751）")

# ---- L3：队友被打到 0 → 回避发动，HP 停 1、计数 -1 ---------------------
T = 1                      # ノエル（非持有者）
c.state["role_hp"][T] = 100
c.state["role_hp_max"][T] = 5000
before = int(B._fx_role(c, T).get("survive_left") or 0)
dmg, procd = B._apply_player_damage(c, T, 999, magic=False,
                                    reacquire=False)
after = int(B._fx_role(c, T).get("survive_left") or 0)
assert int(c.state["role_hp"][T]) == 1, c.state["role_hp"][T]
assert procd, (dmg, procd)
assert before == 3 and after == 2, (before, after)
print("L3 OK：Order1 致死伤害 → HP 停 1 / survive %s→%s"
      % (before, after))
print("ALL OK（L1-L3）")
