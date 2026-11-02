# -*- coding: utf-8 -*-
"""wa219 米蕾优每回合CP / 诺艾尔精度向上4条 / ビーチの熱戦（2026-10-24）。

T1 制圧準備（Passive 毎ターンCP+10, CP<130）+ バレットレイン（Command
   毎ターンCP+10）→ 轮到该角色时一次 +20（只飘一条）
T2 精度向上・EX Ⅱ 第4条「被伤害时 AT+15/CP+5」→ CP+5、AT 提前 15
T3 ビーチの熱戦 第2条：クラフト伤害时概率解除**敌方**戦闘不能回避 +
   敌全体 CP-10；玩家自己不吃
T4 ビーチの熱戦 第1条：敌方行动延迟 +30%（case1064）
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

SPEC = {"roles": [990305], "uids": ["t"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [100000.0], "atk": [24621],
        "atk_list": [24621]}


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def front(c, order=0):
    """把指定 Order 的 ATB 拉到最前（_cp_turn_gain 只看当前出手者）。"""
    for u in c.state.get("atb") or []:
        u[2] = 0 if int(u[0]) == order else 1000


def make(skills, deploy=(5401,), owner=5401, others=()):
    orig = B._passive_skill_ids
    B._passive_skill_ids = lambda conn, rid: (
        [int(x) for x in skills] if int(rid) == int(owner)
        else [int(x) for x in others])
    try:
        c = C({"deploy": list(deploy), "team_sub": []})
        B.run_auto_battle(c, dict(SPEC))
    finally:
        B._passive_skill_ids = orig
    c.pushes[:] = []
    return c


# ---- T1 米蕾优：Passive +10 与 Command +10 合并为一次 +20 ----
# 两者都是「味方全体」→ 队里每人轮到时都 +20（不是只加米蕾优自己）。
c = make([129931, 129913], deploy=(5401, 61206), owner=5401)
auras = (c.state.get("passive_fx") or {}).get("auras") or []
assert any(a.get("cp_per_turn_below") == [[130, 10]] for a in auras), auras
assert any(int(a.get("cp_per_turn") or 0) == 10 for a in auras), auras
c.state["cp"] = {0: 100, 1: 100}
c.state.pop("cp_float_q", None)
c.state.pop("cp_turn_applied", None)
front(c, 0)
new = B._cp_turn_gain(c)
assert new == 120, new
q = c.state.get("cp_float_q") or []
assert q == [[0, 20]], q          # 合并成一条 +20，不分成两条 +10
front(c, 1)                       # 队友回合也吃同一个 Passive/Command
c.state["cp_turn_applied"] = None
new1 = B._cp_turn_gain(c)
assert new1 == 120, new1
assert (c.state.get("cp_float_q") or []) == [[0, 20], [1, 20]]
print("T1 OK：制圧準備+バレットレイン → 每人回合一次 CP+20（单条飘字）")

# ---- T2 诺艾尔 精度向上 EX Ⅱ 第4条：被伤害 AT+15/CP+5 ----
# 精密向上同様は「味方全体」：诺艾尔持有，队友受伤也生效。
c = make([129772], deploy=(5401, 61206), owner=61206)
c.state["role_hp"] = [5000, 5000]
c.state["role_hp_max"] = [5000, 5000]
c.state["cp"] = {0: 100, 1: 100}
c.state.pop("cp_float_q", None)
atb0 = [u for u in (c.state.get("atb") or []) if int(u[0]) == 0]
assert atb0, c.state.get("atb")
d0 = int(atb0[0][2])
B._apply_player_damage(c, 0, 100)   # 受伤的是队友 Order0
assert int(c.state["role_hp"][0]) == 4900, c.state["role_hp"]
assert B._cp_get(c, 0) == 105, B._cp_get(c, 0)
assert (c.state.get("cp_float_q") or []) == [[0, 5]], c.state.get("cp_float_q")
d1 = [u for u in (c.state.get("atb") or []) if int(u[0]) == 0][0][2]
assert int(d1) == d0 - 15, (d0, d1)
print("T2 OK：队友受伤 → CP+5（飘字）/ AT 提前 15（%s→%s）" % (d0, d1))

# ---- T2b 被动常驻图标：制圧準備 / 精度向上（190088/190089） ----
c = make([1298241], deploy=(5401, 61206), owner=5401)
disp = c.state.get("passive_icon_display") or []
assert sorted(s for _u, s in disp) == [190088, 190088], disp
c = make([1296191], deploy=(5401, 61206), owner=61206)
disp = c.state.get("passive_icon_display") or []
assert sorted(s for _u, s in disp) == [190089, 190089], disp
# 精度向上・烈 自带 add 图标 1366 → 不应再额外挂 190089
c = make([1296261], deploy=(5401, 61206), owner=61206)
disp = c.state.get("passive_icon_display") or []
assert not any(s == 190089 for _u, s in disp), disp
# ビーチの熱戦 目前没有图标映射 → 不挂
c = make([1296201], deploy=(5401, 61206), owner=61206)
disp = c.state.get("passive_icon_display") or []
assert not any(s in (190088, 190089) for _u, s in disp), disp
print("T2b OK：制圧準備/精度向上 常驻图标已挂；已有 add 图标/未映射的跳过")

# ---- T3 ビーチの熱戦 第2条：只作用于敌方 ----
c = make([1296203])                # Ⅲ = 100% / CP-30
c.state["battle_type"] = 2
c.state["challenge_dmg"] = 0
c.state["cp"] = {0: 100, 1: 100}
c.state["mob_hp"] = [10000.0]
c.state["enemy_survive"] = {
    "1": {"cap": 3, "left": 3, "add": 12311}}
c.state["pstatus"] = {"1": [{"id": 12311, "case": 1058,
                             "params": [3, 0, 0, 0, 0, 0], "left": 3}]}
_orig_ids = B._passive_skill_ids
B._passive_skill_ids = lambda conn, rid: [1296203]
try:
    proc = B._enemy_scope_proc_info(c, 0)
finally:
    B._passive_skill_ids = _orig_ids
assert proc and proc.get("chance") == 100 and proc.get("cp") == 30, proc
assert B._apply_enemy_scope_proc(c, 0, proc, {})
assert int(c.state["enemy_survive"]["1"]["left"]) == 0
assert int(c.state["enemy_survive"]["1"]["cap"]) == 0
assert not [x for x in (c.state["pstatus"]["1"])
            if int(x.get("id") or 0) == 12311]
assert B._cp_get(c, 1) == 70, B._cp_get(c, 1)
assert B._cp_get(c, 0) == 100, B._cp_get(c, 0)   # 玩家自己不吃
q = c.state.get("cp_float_q") or []
assert all(int(x[0]) == 1 for x in q) and any(int(x[1]) == -30 for x in q), q
print("T3 OK：ビーチの熱戦 → 敌方解除回避 + 敌 CP-30；玩家 CP 不变")

# ---- T5 シークレットコード：debuff 图标 = Mireille5/1465，双方共用 ----
with open(os.path.join(HERE, "command_named_buffs.json"),
          encoding="utf-8") as _f:
    _cmd = json.load(_f)["シークレットコード"]
with open(os.path.join(HERE, "passive_named_buffs.json"),
          encoding="utf-8") as _f:
    _pnb = json.load(_f)["シークレットコード"]
with open(os.path.join(HERE, "passive_icon_status.json"),
          encoding="utf-8") as _f:
    _pis = json.load(_f)["シークレットコード"]
assert _cmd["target"] == "enemy"
assert (_cmd["icon_status"], _cmd["icon_sprite"],
        _cmd["icon_sprite_id"]) == (190076, "Mireille5", 1465), _cmd
assert (_pnb["icon_status"], _pnb["icon_sprite"],
        _pnb["icon_sprite_id"]) == (190076, "Mireille5", 1465), _pnb
assert (_pis["status"], _pis["sprite"], _pis["sprite_id"]) == (
    190076, "Mireille5", 1465), _pis
print("T5 OK：シークレットコード debuff 图标 = Mireille5/1465（190076），"
      "我方指挥技同图")

# ---- T4 ビーチの熱戦 第1条：敌方行动延迟 +30% ----
c.state["pstatus"] = {"1": [{"id": 11578, "case": 1064,
                             "params": [0, 0, 30, 0, 0, 0], "left": 99}]}
base = 30.0
got = B._apply_skill_tarry(c, 1, 24621, base)
assert abs(got - 39.0) < 0.001, got
print("T4 OK：敌方延迟 30 → 39（+30%%）")

print("ALL OK（wa219）")
