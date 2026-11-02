# -*- coding: utf-8 -*-
"""③⁷⁹d 复现：AT 奖励 Guard 端到端（玩家打带 Guard 的敌人 / 敌人打带 Guard 的玩家）。

用 _test_damage.make_conn 的同一套最小战斗（4 人队 + 1 只怪）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import quests as Q

Q.persist = lambda conn: None

ROSTER = [2505, 302, 62112, 62006]


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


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


def make_conn(mob_role=100128, hp=50000.0, spd=16.0, atk=9301):
    c = FakeConn({})
    c.state["deploy"] = list(ROSTER)
    spec = {"roles": [mob_role], "uids": ["t-%s" % mob_role], "group": 1,
            "lv": 1, "spds": [spd], "hps": [hp], "atk": atk, "atk_list": [atk]}
    B.run_auto_battle(c, spec)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.state["mob_hp"] = [float(hp)]
    c.pushes.clear()
    return c


def attack(c, caster, skill, tgt, is_spell=False):
    c.pushes.clear()
    strs = [json.dumps([caster + 1]), json.dumps([tgt + 1]),
            json.dumps(skill), json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs, is_spell=is_spell), "on_player_attack 应成功"
    return last_infos(c)[0]


print("======== AT Guard 端到端 ========")
# ③⁷⁹f（用户口径）：Guard 是给**拿到奖励的人**的负面 buff——
# 他这一回合出手打谁，谁就必定 guard（伤害 0）。

# ---- G1：玩家 0 的 AT 奖励是 Guard → 他的普攻应 0 伤害 ----
c = make_conn()
efo = B.enemy_first_order(c)
assert efo == 4, efo
hps0 = list(c.state["mob_hp"])
print("开战 mob_hp", hps0, "efo", efo)

c.state["at_bonus_queue"] = [251, 2, 2, 2]     # 251 = Guard（队首）
c.state.pop("at_bonus_done_order", None)
# 不预先调 _at_bonus_begin：on_player_attack 内部会在出手时按队首挂旗标
info = attack(c, 0, 8012, efo)
assert B._at_bonus_flag(c, 0, "at_guard"), "玩家 Guard 旗标应已挂上"
item = info["attackees_info"][str(efo)]
assert item.get("is_guard") is True, item
assert int(item.get("diff_hp") or 0) == 0, item
hps1 = list(c.state["mob_hp"])
assert hps1 == hps0, ("Guard 下敌人血量不应变化", hps0, hps1)
print("G1 OK：玩家（带 Guard）普攻被 guard（diff_hp=%s，血量 %s→%s）"
      % (item["diff_hp"], hps0, hps1))

# ---- G2：敌方拿到 Guard → 它的アーツ应 0 伤害 ----
c2 = make_conn()
efo2 = B.enemy_first_order(c2)
c2.state["at_bonus_queue"] = [251, 2, 2, 2]
c2.state.pop("at_bonus_done_order", None)
B._at_bonus_begin(c2, efo2)                    # 敌方回合开始：挂 Guard
assert B._at_bonus_flag(c2, efo2, "at_guard"), "敌方 Guard 旗标应已挂上"
rh0 = list(c2.state["role_hp"])
art = None
for a in (B.mob_skill_info(100128).get("arts") or []):
    art = a
    break
print("敌方アーツ id", art)
c2.pushes.clear()
B._enemy_art_fire(c2, efo2, art or 180, [0], {"x": 7, "y": 4})
infos = last_infos(c2)
used = [i for i in infos if i.get("caster") == [efo2]]
assert used, infos
it = used[-1]["attackees_info"].get("0") or {}
assert it.get("is_guard") is True, it
assert int(it.get("diff_hp") or 0) == 0, it
rh1 = list(c2.state["role_hp"])
assert rh1[0] == rh0[0], ("Guard 下玩家血量不应变化", rh0[0], rh1[0])
print("G2 OK：敌方アーツ被 Guard（diff_hp=%s，HP %s→%s）"
      % (it["diff_hp"], rh0[0], rh1[0]))

# ---- G3：玩家アーツ（103→101 两段）在 Guard 回合应被 guard ----
# 复现 2026-10-22 实机：103 吟唱开始时队首是 Critical，226 把队列推进到
# 下一格 Guard；101 发动是新回合，必须重新按当前队首挂 Guard 旗标。
c3 = make_conn()
efo3 = B.enemy_first_order(c3)
c3.state["at_bonus_queue"] = [111, 251, 2, 2]   # Critical → Guard
c3.state.pop("at_bonus_done_order", None)
c3.state.pop("at_bonus_applied", None)
c3.state["at_bonus_turn_seq"] = 0
assert B.on_player_spell(c3, [1, 221], [json.dumps({"x": 9, "y": 10})])
assert not B._at_bonus_flag(c3, 0, "at_guard"), "103 时队首是 Critical"
c3.pushes.clear()
info3 = attack(c3, 0, 221, efo3, is_spell=True)
assert B._at_bonus_flag(c3, 0, "at_guard"), "101 发动时应挂 Guard"
item3 = info3["attackees_info"][str(efo3)]
assert item3.get("is_guard") is True, item3
assert int(item3.get("diff_hp") or 0) == 0, item3
assert c3.state["mob_hp"] == [50000.0], c3.state["mob_hp"]
print("G3 OK：アーツ两段（103 Critical → 101 Guard）发动被 guard（diff_hp=%s）"
      % item3["diff_hp"])

print("ALL OK — Guard 端到端")
