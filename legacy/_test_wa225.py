# -*- coding: utf-8 -*-
"""wa225 自测：受付嬢キリカ「泰斗流奥義皆伝」按「味方全体」作用于队友。

用户："雾香的泰斗流奥义的第2条有实装到队友身上吗，怎么只见雾香一个人
AT UP"。原文首行「補助クラフト（Passive）：味方全体」，第2条
「通常攻撃/攻撃クラフト/アーツを使用して敵にダメージ与える時、対象の敵の
CP-30、自身にAT+5」→ 每个味方出手都应触发（自身 = 出手的那个人）。

  K1 aura：125541 的 30/5、30/10、行动结束 CP+10 记在 aura，
     _fx_party_at 对全队 4 人都可见。
  K2 队友（ミレイユ Order0）普攻命中 → 敌 CP-30；AT UP（8057）
     params[0]=5 随攻击包下发。
  K3 队友（ノエル Order1）被打 → 战场敌全体 CP-30、自身 AT+10
     （8057 排队；另有精度向上 AT+15）。
  K4 队友行动结束 → 得 aura 的 CP+10（224 同步）。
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
        self.addr = "test-wa225"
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

# ---- K1：125541 在 aura 里，全队可见 ------------------------------------
a = next((x for x in (c.state.get("passive_fx") or {}).get("auras") or []
          if int(x.get("on_damage_enemy_cp") or 0)), None)
assert a is not None, (c.state.get("passive_fx") or {}).get("auras")
assert int(a.get("on_damage_enemy_cp")) == 30, a
assert int(a.get("on_damage_enemy_cp_at")) == 5, a
assert int(a.get("on_hurt_enemy_cp")) == 30, a
assert int(a.get("on_hurt_cp_at")) == 10, a
assert int(a.get("action_end_cp")) == 10, a
for o in range(n):
    pt = B._fx_party_at(c, o)
    assert int(pt.get("on_damage_enemy_cp") or 0) == 30, (o, pt)
    assert int(pt.get("on_hurt_cp_at") or 0) == 10, (o, pt)
    assert int(pt.get("action_end_cp") or 0) == 10, (o, pt)
print("K1 OK：125541 aura（order %s）→ 全队 30/5、30/10、行动结束 CP+10"
      % a.get("order"))

# ---- K2：队友出手 → 敌 CP-30 + AT UP(5) ---------------------------------
B._quest_arts_only = lambda conn: False
B.roll_hit = lambda conn, a_, t_, s_: (True, 100)
efo = B.enemy_first_order(c)
e_cp0 = B._cp_get(c, efo)
c.pushes = []
skill = B.PLAYER_ATK_SKILL
ok = B.on_player_attack(
    c, [json.dumps([1]), json.dumps([efo + 1]), json.dumps(skill),
        json.dumps({"x": 7, "y": 4})], False)
assert ok, "on_player_attack 返回 False"
# 敌被击中本身还有基础 +5（CP_GAIN_HURT）→ 净变化 -30 +5 = -25
assert B._cp_get(c, efo) == max(0, e_cp0 - 25), (e_cp0,
                                                 B._cp_get(c, efo))
_atup5 = False
for mod, u32, s32, strs in c.pushes:
    if mod != B.R.C_BATTLE or not u32 or u32[0] != [B.C2_SKILL_POLLING]:
        continue
    for blk in (strs or []):
        for s in (blk or []):
            if not s or not s.startswith("["):
                continue
            try:
                arr = json.loads(s)
            except ValueError:
                continue
            for it in (arr if isinstance(arr, list) else []):
                if not isinstance(it, dict) or it.get("skill") != 100000:
                    continue
                ai = (it.get("attackees_info") or {}).get("0") or {}
                for x in (ai.get("status") or []):
                    sd = x.get("status") or {}
                    if int(sd.get("id") or 0) == 8057 and int(
                            (sd.get("case_params") or [0])[0]) == 5:
                        _atup5 = True
assert _atup5, "Order0 出手没有 AT UP(5) 演出"
print("K2 OK：Order0（ミレイユ）出手 → 敌 CP %s→%s / AT UP(5)"
      % (e_cp0, B._cp_get(c, efo)))

# ---- K3：队友被打 → 敌全体 CP-30、自身 AT+10（8057 排队） ---------------
enemy_cps = {o: B._cp_get(c, o) for o in B.enemy_orders(c)}
c.state.pop("pending_at_up_fx", None)
B._apply_player_damage(c, 1, 100, magic=False, reacquire=False)
for o, v in enemy_cps.items():
    assert B._cp_get(c, o) == max(0, v - 30), (o, v, B._cp_get(c, o))
_q = c.state.get("pending_at_up_fx") or []
assert [1, 10] in _q, _q
print("K3 OK：Order1（ノエル）被打 → 敌全体 CP-30 / AT+10（队列 %s）" % _q)

# ---- K4：队友行动结束 → CP+10（aura） -----------------------------------
c.pushes.clear()
cp0 = B._cp_get(c, 0)
B._passive_text_action_end(c, 0)
cp1 = B._cp_get(c, 0)
assert cp1 >= cp0 + 10, (cp0, cp1)
_p224 = [p for p in c.pushes if p[1] and p[1][0] and p[1][0][0] == 224
         and p[2] and int(p[2][0][0]) == 0 and int(p[2][0][1]) == 5]
assert _p224 and int(_p224[-1][2][0][2]) == cp1, (_p224, cp1)
print("K4 OK：Order0 行动结束 CP %s→%s（含 aura +10）" % (cp0, cp1))
print("ALL OK（K1-K4）")
