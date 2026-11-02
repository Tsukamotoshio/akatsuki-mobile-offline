# -*- coding: utf-8 -*-
"""wa264 2026-10-26 用户四项实报自测。

T1 自动/半自动普攻只打一个目标（旧实现打全体）
T2 自动普攻会先走到目标射程内（move_to / player_pos_by_order）
T3 普攻/战技命中 +10 CP 不跳字（cp_float_q 不入队）
T4 151 手配魔獣：残留的其他 battle_mobs 被丢弃，重开 60151
T5 训练 trigger 判定
T6 结算开始即清 battle_mobs
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
fails = []


def chk(name, cond, detail=""):
    print("%-4s %-56s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self):
        self.state = {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_auto_conn(n=3):
    c = C()
    B.run_auto_battle(c, {
        "roles": [100128] * n, "uids": ["e%d" % i for i in range(n)],
        "group": 1, "lv": 1, "spds": [20.0] * n, "hps": [100000.0] * n,
        "atk": 9301, "atk_list": [9301],
    })
    npl = max(4, B.enemy_first_order(c))
    c.state["role_hp"] = [5000] * npl
    c.state["role_hp_max"] = [5000] * npl
    c.state["mob_hp"] = [100000.0] * n
    c.state["pstatus"] = {}
    efo = B.enemy_first_order(c)
    c.state["atb"] = [[0, 100, 0, 0]] + [[efo + i, 10, 50 + i, i + 1]
                                          for i in range(n)]
    B._normalize_atb(c.state["atb"])
    c.pushes.clear()
    return c, efo


def last_info(c):
    out = {}
    for _m, _u, s32, strs in c.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END \
                and strs and strs[0]:
            slots = strs[0]
            if len(slots) == 1:
                continue
            raw = slots[1] if slots[0] == "[]" else slots[0]
            try:
                arr = json.loads(raw)
                if arr:
                    out = arr[-1]
            except ValueError:
                pass
    return out


# ---- T1/T2 自动战斗单体 + 走位 ----
c1, e1 = make_auto_conn(3)
_pos0 = B._order_pos(c1, 0)
chk("T1 auto acts", B.on_action_request(c1, [1]) is True)
info1 = last_info(c1)
keys1 = list((info1.get("attackees_info") or {}).keys())
chk("T1 single target", len(keys1) == 1, keys1)
chk("T1 target is enemy", bool(keys1) and int(keys1[0]) >= e1, keys1)
_pos1 = B._order_pos(c1, 0)
chk("T2 moved toward target", _pos1 != _pos0, (_pos0, _pos1))
_tp = B._enemy_pos(c1, int(keys1[0])) if keys1 else (0, 0)
_d_old = abs(_pos0[0] - _tp[0]) + abs(_pos0[1] - _tp[1])
_d_new = abs(_pos1[0] - _tp[0]) + abs(_pos1[1] - _tp[1])
chk("T2 closer after move", _d_new < _d_old, (_d_old, _d_new))

# ---- T3 命中 +10 CP 不跳字 ----
c3 = C()
c3.state["deploy"] = [201]
B.run_auto_battle(c3, {"roles": [100128], "uids": ["e"], "group": 1,
                       "lv": 1, "spds": [20.0], "hps": [50000.0],
                       "atk": 9301, "atk_list": [9301]})
npl3 = B.enemy_first_order(c3)
c3.state["role_hp"] = [5000] * npl3
c3.state["role_hp_max"] = [5000] * npl3
c3.state["mob_hp"] = [50000.0]
c3.state["pstatus"] = {}
c3.state["cp"] = {0: 100}
c3.state["player_pos_by_order"] = {"0": B._enemy_pos(c3, npl3)}
c3.pushes.clear()
ok3 = B.on_player_attack(c3, [
    json.dumps([1]), json.dumps([npl3 + 1]), json.dumps(8012),
    json.dumps({"x": B._enemy_pos(c3, npl3)[0],
                "y": B._enemy_pos(c3, npl3)[1]})])
chk("T3 attack ok", ok3 is True)
chk("T3 cp +10 landed", B._cp_get(c3, 0) == 110, B._cp_get(c3, 0))
chk("T3 no cp float", not (c3.state.get("cp_float_q") or []),
    c3.state.get("cp_float_q"))

# ---- T4 151 残留 battle_mobs 丢弃 ----
c4 = C()
c4.state["quests"] = {"151": {"id": 151, "status": 3,
                              "completed_step": 1, "pending_step": 2}}
c4.state["battle_mobs"] = {"roles": [100128], "trigger_id": 70001,
                           "group": 1901, "hps": [10.0]}
_orig_push = B.push_start_battle
B.push_start_battle = lambda conn: True
try:
    Q._q151_start_battle(c4)
finally:
    B.push_start_battle = _orig_push
_bm4 = c4.state.get("battle_mobs") or {}
chk("T4 stale discarded", int(_bm4.get("trigger_id") or 0) == 60151,
    _bm4.get("trigger_id"))
chk("T4 151 mob role", _bm4.get("roles") == [106024], _bm4.get("roles"))
# 2026-10-26 用户：151 的怪只留 100 HP（客户端 RoleData + 服务器账本都要 100）
_er4 = (_bm4.get("enemy_roles") or [{}])[0]
_attr4 = _er4.get("attribute") or {}
chk("T4 151 hp spec=100", float((_bm4.get("hps") or [0])[0]) == 100.0,
    _bm4.get("hps"))
chk("T4 151 hp RoleData=100",
    float(_attr4.get("1") or 0) == 100.0 and float(_attr4.get("2") or 0) == 100.0,
    {k: _attr4.get(k) for k in ("1", "2")})
chk("T4 151 no mob clone", _bm4.get("client_mob_ids") == [],
    _bm4.get("client_mob_ids"))
chk("T4 151 hp_override", _bm4.get("hp_override") is True,
    _bm4.get("hp_override"))

# ---- T5 训练 trigger 判定仍正常 ----
chk("T5 training 70001", B._training_trigger(70001) is True)
chk("T5 not training 60151", B._training_trigger(60151) is False)

# ---- T6 结算开始即清 battle_mobs（训练战分支早退也能清） ----
c6 = C()
c6.state["battle_mobs"] = {"trigger_id": 70001, "roles": [100128],
                           "hps": [10.0], "group": 1901}
c6.state["battle_won"] = True
try:
    B.push_end_reward(c6)
except Exception:
    pass
chk("T6 battle_mobs cleared", "battle_mobs" not in c6.state,
    c6.state.get("battle_mobs"))

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (T1-T6)")
