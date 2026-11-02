# -*- coding: utf-8 -*-
"""wa224 自测：「ダメージを受ける度にAT+15/CP+10」的飘字与 AT UP 演出。

用户问"飘字和ATUP有正常各自演出吗"。效果本体（全队 aura）已在
wa223 前后验证；本批补的是**演出**：

  H1 效果来源：水着ノエル（61205）的補助クラフト「精度向上」
     （1296191，味方全体）→ aura 记 on_hurt AT+15/CP+10，
     _fx_party_at 对全队 4 人都返回 15/10。
  H2 被伤害者：_apply_player_damage 实际扣血后 CP+10（进飘字队列）、
     AT 提前 15；0 伤害（盾挡）不触发。
  H3 攻击包：225 第一槽 attackees_info[target].status 带 8057
     （case 263 / case_params[0]=15）→ 客户端动画结束飘 **AT UP**；
     第二槽 battleTickInfo 带 diff_cp=10（CP 飘字）。
  H4 演出后清理：pstatus 无 8057 残留、S_STATUS 514 已推、
     pending_status_remove 有 (target, 8057, …) 供下一包清光效。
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
        self.addr = "test-wa224"
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


with open("save_state.json", encoding="utf-8") as f:
    d = json.load(f)
# 不含キリカ（125541 另有被伤害 AT+10，会干扰本测试的 AT-15 断言）
d["deploy"] = [64905, 61205, 2305]
c = FakeConn(d)
spec = {"roles": [990305], "uids": ["t-990305"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [999999.0], "atk": [9301],
        "atk_list": [9301]}
B.run_auto_battle(c, spec)
n = len(B.player_starter_roles(c))
c.state["role_hp"] = [5000] * (n + 1)
c.state["role_hp_max"] = [5000] * (n + 1)
c.state["cp"] = {o: 100 for o in range(n + 1)}
c.state["in_battle"] = True

# ---- H1：aura 全队 15/10 ------------------------------------------------
fx = c.state.get("passive_fx") or {}
_aura = next((a for a in (fx.get("auras") or [])
              if int(a.get("on_hurt_self_at") or 0) == 15), None)
assert _aura is not None, fx.get("auras")
assert int(_aura.get("on_hurt_self_cp") or 0) == 10, _aura
for o in range(n):
    pt = B._fx_party_at(c, o)
    assert int(pt.get("on_hurt_self_at") or 0) == 15, (o, pt)
    assert int(pt.get("on_hurt_self_cp") or 0) == 10, (o, pt)
print("H1 OK：aura order %s → 全队 %s 人 AT+15/CP+10"
      % (_aura.get("order"), n))

# ---- H2：被伤害者 CP+10 / AT-15 -----------------------------------------
T = 1                       # 水着ノエル（aura 持有者，无文本盾）
_atb_before = next(int(u[2]) for u in c.state["atb"] if int(u[0]) == T)
_old_cp = int(c.state["cp"][T])
_dealt, _ = B._apply_player_damage(c, T, 100, magic=False,
                                   reacquire=False)
assert _dealt == 100, _dealt
_atb_after = next(int(u[2]) for u in c.state["atb"] if int(u[0]) == T)
assert _atb_after == max(0, _atb_before - 15), (_atb_before, _atb_after)
assert int(c.state["cp"][T]) == _old_cp + 10, c.state["cp"][T]
_q = c.state.get("cp_float_q") or []
assert [T, 10] in _q, _q
# wa224b（用户）：基础的挨打 CP+5 不飘字——账本照加，但不进飘字队列。
_cp5 = B._cp_add(c, T, B.CP_GAIN_HURT, show=False)
assert _cp5 == _old_cp + 15, _cp5
_q = c.state.get("cp_float_q") or []
assert [T, 5] not in _q, _q
print("H2 OK：Order %s 受击 → AT %s→%s / CP %s→%s（飘字队列 %s）"
      % (T, _atb_before, _atb_after, _old_cp, c.state["cp"][T], _q))

# ---- H3/H4：攻击包带 8057 + diff_cp，演出后清理 ------------------------
c.pushes.clear()
_eo = B.enemy_first_order(c)
B.push_action(c, _eo, [T], 24623, move_to=(8, 8), target_point=(7, 7),
              damage=100, kill=False,
              role_update={T: {"hp": int(c.state["role_hp"][T])}},
              diffs={T: -100}, advance=False, main_skill=True)
# 225 走 DataSegment 分片：先一包 ["1"]（片数），第二包才是 infos+tick。
_pk = next(p for p in c.pushes
           if p[1] and p[1][0] and p[1][0][0] == B.C2_SKILL_POLLING
           and p[3] and p[3][0] and len(p[3][0]) >= 2)
_infos = json.loads(_pk[3][0][0])
_tick = json.loads(_pk[3][0][1])
_info = next(i for i in _infos if int(i["skill"]) == 24623)
_st = (_info["attackees_info"][str(T)].get("status") or [])
_st8057 = [x for x in _st if int(x["status"]["id"]) == 8057]
assert _st8057, _st
assert int(_st8057[0]["status"]["case_params"][0]) == 15, _st8057
_cpv = [int(i["attackees_info"][str(T)]["diff_cp"]) for i in _tick
        if (i.get("attackees_info") or {}).get(str(T), {})
        .get("show_cp_diff")]
assert _cpv == [10], _cpv      # 只有被动 +10 飘字；基础 +5 不飘
print("H3 OK：attackees_info 带 8057（params[0]=15）+ tick 带 diff_cp=10")

_seq = (c.state.get("pstatus") or {}).get(str(T)) or []
assert not [it for it in _seq if int(it.get("id") or 0) == 8057], _seq
_s514 = [p for p in c.pushes if p[1] and p[1][0]
         and p[1][0][0] == 514 and len(p[1]) > 1
         and int(p[1][1][0]) == 8057]
assert _s514, [p for p in c.pushes if p[0] == B.R.C_STATUS]
_pend = c.state.get("pending_status_remove") or []
assert any(int(x[0]) == T and int(x[1]) == 8057 for x in _pend), _pend
print("H4 OK：pstatus 已清 / 514 已推 / pending remove 已排")
print("ALL OK（H1-H4）")
