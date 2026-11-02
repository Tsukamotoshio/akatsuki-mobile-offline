# -*- coding: utf-8 -*-
"""wa242：2026-10-25 用户五条实报修复自测 F1-F9。

F1  回复クラフト 122233（バイタルカノン Ⅲ）实际回血 + 正值飘字
F2  回复技能顺带解除状态异常（技能说明「全状態異常/能力低下を解除」）
F3  石化 status 110 挂上就推 213 Unactionable（客户端不再弹操作盘）
F4  替补换上场：被 park 的 9,000,000 延迟重置为 CalcDelay(20, SPD)
F5  我方詠唱中被敌方普攻打倒 → cancel_spell + 清咏唱账本
F6  敌方普攻/战技咏唱者自身被打倒 → cancel_spell（同 F5，走敌路径）
F7  敌方アーツ发动补释放后延迟（advance=True + tarry=_delay）
F8  玩家アーツ发动补释放后延迟（advance=True + tarry=_delay）
F9  月曜BOSS 自身アーツ发动补释放后延迟
"""
import json
import os
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
fails = []


def chk(name, cond, detail=""):
    print("%-4s %-52s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob_role=100128, hp=50000.0, spd=16.0, atk=9301, deploy=None):
    c = C()
    if deploy:
        c.state["deploy"] = list(deploy)
    spec = {"roles": [mob_role], "uids": ["t-%s" % mob_role], "group": 1,
            "lv": 1, "spds": [spd], "hps": [hp],
            "atk": atk, "atk_list": [atk]}
    B.run_auto_battle(c, spec)
    efo = B.enemy_first_order(c)
    for k in list(c.state.get("pstatus") or {}):
        if int(k) >= efo:
            c.state["pstatus"].pop(k)
    n = max(5, efo + 1)
    c.state["role_hp"] = [5000] * n
    c.state["role_hp_max"] = [5000] * n
    c.pushes.clear()
    return c, efo


def enemy_first(c):
    efo = B.enemy_first_order(c)
    for u in c.state["atb"]:
        u[2] = 1 if u[0] >= efo else 900
    return efo


def polls(conn):
    out = []
    for _, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(tuple(slots))
    return out


def last_infos(conn):
    ps = [p for p in polls(conn) if len(p) >= 2]
    if not ps:
        return []
    main, tick = ps[-1]
    raw = tick if (main == "[]" and tick != "[]") else main
    try:
        return json.loads(raw)
    except ValueError:
        return []


def has(conn, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in conn.pushes)


# ---- F1/F2 回复クラフト ----
c1, e1 = make_conn(deploy=[1606])           # ティータ ★6
c1.state["role_hp"] = [3000, 50000]
c1.state["role_hp_max"] = [6000, 50000]
c1.state["pstatus"] = {"0": [{"id": 101, "case": 1046, "left": 3,
                              "params": [3, 0, 0, 0, 0, 0]}]}
_orig_pca = B._player_combat_attr
B._player_combat_attr = lambda conn, order, attr: 1000.0
try:
    strs1 = [json.dumps([1]), json.dumps([1]), json.dumps(122233),
             json.dumps({"x": 7, "y": 4})]
    ok1 = B.on_player_attack(c1, strs1)
finally:
    B._player_combat_attr = _orig_pca
chk("F1 cast ok", ok1)
chk("F1 heal amount", c1.state["role_hp"][0] == 5100
    and 5100 <= c1.state["role_hp_max"][0], c1.state["role_hp"][0])
infos1 = last_infos(c1)
ai1 = (infos1[0]["attackees_info"].get("0") if infos1 else None) or {}
chk("F1 positive diff", ai1.get("diff_hp") == 2100, ai1)
chk("F2 cleanse", not any(int(x.get("case") or 0) == 1046
                          for x in (c1.state["pstatus"].get("0") or [])),
    c1.state["pstatus"].get("0"))

# ---- F3 石化挂上即推 213 ----
c3, e3 = make_conn(mob_role=990300, hp=1000.0)
c3.state["monday_boss"] = {"active": True, "role": 990300, "boss_order": e3,
                           "phase": 1, "hp_max": 1000.0,
                           "initial_alive": 1, "guard_used": {},
                           "icon": False, "icon_pending": False}
c3.state["role_hp"] = [1000, 1000]
c3.state["pstatus"] = {}
c3.pushes.clear()
_old_res = B._status_resisted
B._status_resisted = lambda *a: False
with mock.patch("random.random", return_value=0.1), \
        mock.patch("random.choice",
                   side_effect=lambda seq: 110 if 110 in seq else seq[0]):
    B._monday_boss_try_petrify(c3, e3, 0, {}, set())
B._status_resisted = _old_res
flags = [p for p in c3.pushes
         if p[1] and p[1][0] and p[1][0][0] == 213]
chk("F3 213 pushed", bool(flags), c3.pushes)
chk("F3 unactionable flag", bool(flags) and json.loads(flags[-1][3][0][0])
    .get("5") == 1, flags[-1] if flags else None)

# ---- F4 替补上场 AT 不再 9,000,000 ----
c4, e4 = make_conn(deploy=[2505, 302, 1606, 62006])
c4.state["team_sub"] = [62112]
c4.state["role_hp"] = [0, 5000, 5000, 5000, 5000]
c4.state["role_hp_max"] = [5000] * 5
# ⚠️ wa243：真实战斗里 `_park_dead_in_atb` 设 9,000,000 之后，
# `_advance_atb` 末尾的 `_normalize_atb` 会整体减去队首延迟（几十），
# 死者的 delay 会变成 8,999,9xx —— 不能再拿 >= 9,000,000 当滞留判据。
for u in c4.state["atb"]:
    if u[0] == 0:
        u[1] = 10
        u[2] = 8999985
        if len(u) > 3:
            u[3] = 0
B._swap_orders(c4, 0, 4)
u0 = [u for u in c4.state["atb"] if u[0] == 0][0]
chk("F4 delay reset", int(u0[2]) < 100000, u0)
chk("F4 bench hp swapped", c4.state["role_hp"][0] == 5000,
    c4.state["role_hp"])
# 复活同款：normalize 后的 8,999,9xx 也必须被 _unpark_atb 拉回
for u in c4.state["atb"]:
    if u[0] == 3:
        u[2] = 8999985
B._unpark_atb(c4, [3])
u3 = [u for u in c4.state["atb"] if u[0] == 3][0]
chk("F4b unpark normalized", int(u3[2]) < 100000, u3)

# ---- F5 我方咏唱中被普攻打倒 → cancel_spell ----
c5, e5 = make_conn(deploy=[2505, 302, 1606, 62006])
e5 = enemy_first(c5)
c5.state["role_hp"] = [5000, 5000, 1, 5000, 50000]
c5.state["role_hp_max"] = [5000, 5000, 5000, 5000, 50000]
B._spelling_set(c5, 2, 1142, 0, (3, 3))
_orig_pick = B._pick_player_target
B._pick_player_target = lambda conn: 2
_a0, _c0 = B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE
B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = 0.0, 0.0
try:
    assert B.on_action_request(c5)
finally:
    B._pick_player_target = _orig_pick
    B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = _a0, _c0
infos5 = last_infos(c5)
ai5 = (infos5[0]["attackees_info"].get("2") if infos5 else None) or {}
chk("F5 dead", c5.state["role_hp"][2] <= 0, c5.state["role_hp"])
chk("F5 cancel flag", ai5.get("cancel_spell") is True, ai5)
chk("F5 spelling cleared", not B._spelling_get(c5, 2))

# ---- F6 玩家アーツ发动：advance=True + 释放后延迟 ----
c6, e6 = make_conn(deploy=[2505, 302, 1606, 62006])
c6.state["role_ep"] = {}
c6.state["role_hp"][0] = 5000
B.on_player_spell(c6, [1, 180], [json.dumps({"x": 6, "y": 2})])
captured = {}
_orig_push = B.push_action


def _cap_push(*a, **kw):
    captured.update(kw)
    return None


B.push_action = _cap_push
try:
    strs6 = [json.dumps([1]), json.dumps([e6 + 1]), json.dumps(180),
             json.dumps({"x": 6, "y": 2})]
    B.on_player_attack(c6, strs6, is_spell=True)
finally:
    B.push_action = _orig_push
chk("F6 advance", captured.get("advance") is True, captured.get("advance"))
chk("F6 post delay", float(captured.get("tarry") or 0) > 0,
    captured.get("tarry"))

# ---- F7 敌方アーツ发动：advance=True + 释放后延迟 ----
c7, e7 = make_conn(mob_role=100286, hp=50000.0, spd=21.0, atk=9028)
e7 = enemy_first(c7)
captured7 = {}
B.push_action = lambda *a, **kw: captured7.update(kw)
try:
    B._enemy_art_fire(c7, e7, 1142, [0], {"x": 7, "y": 4})
finally:
    B.push_action = _orig_push
chk("F7 advance", captured7.get("advance") is True, captured7.get("advance"))
chk("F7 post delay", float(captured7.get("tarry") or 0) > 0,
    captured7.get("tarry"))

# ---- F8 月曜BOSS 自身アーツ：advance=True + 释放后延迟 ----
c8, e8 = make_conn(mob_role=990300, hp=1000.0)
c8.state["monday_boss"] = {"active": True, "role": 990300, "boss_order": e8,
                           "phase": 1, "hp_max": 1000.0,
                           "initial_alive": 1, "guard_used": {},
                           "icon": False, "icon_pending": False}
c8.state["pstatus"] = {}
captured8 = {}
B.push_action = lambda *a, **kw: captured8.update(kw)
try:
    B._monday_boss_self_art_fire(c8, e8, 121)
finally:
    B.push_action = _orig_push
chk("F8 advance", captured8.get("advance") is True, captured8.get("advance"))
chk("F8 post delay", float(captured8.get("tarry") or 0) > 0,
    captured8.get("tarry"))

# ---- F9 敌方 AI 咏唱：spellDelay=0 的アーツ退回 _delay ----
c9, e9 = make_conn(mob_role=990300, hp=1000.0)
c9.state["monday_boss"] = {"active": True, "role": 990300, "boss_order": e9,
                           "phase": 1, "hp_max": 1000.0,
                           "initial_alive": 1, "guard_used": {},
                           "icon": False, "icon_pending": False}
e9 = enemy_first(c9)
cap9 = {}
_orig_cast = B.push_cast_start


def _cap_cast(conn, order, sid, tgt, pt, sd=20):
    cap9["sid"] = sid
    cap9["sd"] = sd
    return True


_orig_choose = B._monday_boss_choose_action
B._monday_boss_choose_action = lambda *a, **k: "art"
B.push_cast_start = _cap_cast
try:
    with mock.patch("random.choice",
                    side_effect=lambda seq, **kw: 24604 if 24604 in seq
                    else list(seq)[0]):
        assert B.on_action_request(c9)
finally:
    B.push_cast_start = _orig_cast
    B._monday_boss_choose_action = _orig_choose
chk("F9 art chosen", int(cap9.get("sid") or 0) == 24604, cap9)
chk("F9 cast delay fallback", float(cap9.get("sd") or 0) >= 10.0, cap9)

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (F1-F9)")
