# -*- coding: utf-8 -*-
"""③⁸⁰ 続16：AT 奖励即死的光效（status 141 / fx 5）。

2026-10-18 用户："AT奖励的即死光效要挂上去"。
服务器在 AT 即死真的打倒目标时，把 status **141**（即死，_fx=5，与爆雷符
132231 的 case 1056 同一个 status）挂进 attackees_info.status —— 客户端
AttackPerformCmd.OnEndFx → Doll.AddStatusFx(5) 播死亡光效。

覆盖：
  D1 玩家带 AT 即死（队首 110）打敌人 → 敌人 HP 0 + attackee.status 140 的
     status.id=141；
  D2 敌人带 AT 即死放アーツ → 我方目标 HP 0 + status 141。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B      # noqa: E402
import quests as Q      # noqa: E402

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
            "lv": 1, "spds": [spd], "hps": [hp], "atk": atk,
            "atk_list": [atk]}
    B.run_auto_battle(c, spec)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.state["mob_hp"] = [float(hp)]
    c.pushes.clear()
    return c


def has_status_141(item):
    for sd in (item or {}).get("status") or []:
        if int(((sd or {}).get("status") or {}).get("id") or 0) == 141:
            return True
    return False


# ---- D1：玩家 AT 即死打敌人 ----
# wa251：AT 即死只被**完全即死免疫**（抵抗率 100）挡下；100128 默认
# 200001 有効率 30（抵抗 70）→ AT 奖励仍然必杀。
c = make_conn()
efo = B.enemy_first_order(c)
assert efo == 4, efo
c.state["at_bonus_queue"] = [110, 2, 2, 2]      # 110 = 即死
c.state.pop("at_bonus_done_order", None)
strs = [json.dumps([0 + 1]), json.dumps([efo + 1]),
        json.dumps(8012), json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c, strs, is_spell=False)
infos = last_infos(c)
main = [i for i in infos
        if str(efo) in (i.get("attackees_info") or {})]
assert main, infos
item = (main[-1].get("attackees_info") or {}).get(str(efo)) or {}
assert int(item.get("diff_hp") or 0) == -50000, item
assert has_status_141(item), ("敌人应挂 status 141", item)
assert B._mob_hp_ledger(c)[0] == 0, B._mob_hp_ledger(c)
print("D1 OK：玩家 AT 即死 -> 敌人 HP 0 + status 141（fx5）")

# ---- D2：敌人 AT 即死放アーツ打我方 ----
c2 = make_conn()
efo2 = B.enemy_first_order(c2)
c2.state["at_bonus_queue"] = [110, 2, 2, 2]
c2.state.pop("at_bonus_done_order", None)
B._at_bonus_begin(c2, efo2)
assert B._at_bonus_flag(c2, efo2, "at_death_actor")
rh0 = list(c2.state["role_hp"])
art = None
for a in (B.mob_skill_info(100128).get("arts") or []):
    art = a
    break
c2.pushes.clear()
B._enemy_art_fire(c2, efo2, art or 180, [0], {"x": 7, "y": 4})
used = [i for i in last_infos(c2) if i.get("caster") == [efo2]]
assert used, "缺敌方アーツ演出包"
it2 = (used[-1].get("attackees_info") or {}).get("0") or {}
assert has_status_141(it2), ("我方目标应挂 status 141", it2)
rh1 = list(c2.state["role_hp"])
assert rh1[0] == 0 < rh0[0], (rh0[0], rh1[0])
print("D2 OK：敌方 AT 即死 -> 我方 HP 0 + status 141（fx5）")

print("ALL OK — AT 即死光效")
