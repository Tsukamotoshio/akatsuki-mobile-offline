# -*- coding: utf-8 -*-
"""wa168 我方莉夏龙爪斩（132211 系 / 实际使用 1322134）附带
炎伤/ DEF DOWN 99 回合。

D1 命中后 pstatus 出现 status 102（炎伤，case 1047）left=99
D2 同时出现 status 120（DEF DOWN，case 519）left=99，DEF -20%
D3 攻击包 attackees_info 的 status 同时带 102/120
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


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn():
    c = C({"deploy": [62112], "team_sub": []})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1,
            "lv": 1, "spds": [16.0], "hps": [2000000.0],
            "atk": 9301, "atk_list": [9301], "hp_override": True}
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["mob_hp"] = [2000000.0]
    c.state["cp"] = {0: 100}
    efo = B.enemy_first_order(c)
    c.pushes.clear()
    return c, efo


def last_infos(c):
    for _, u32, s32, strs in reversed(c.pushes):
        if not (s32 and s32[0] and s32[0][0] == B.POLLING_END
                and strs and strs[0]):
            continue
        slots = strs[0]
        if slots[0] == "1" and len(slots) == 1:
            continue
        raw = slots[0] if slots[0] != "[]" else slots[1]
        return json.loads(raw)
    return []


B._instakill_chance = lambda *a: 0.0
B._status_resisted = lambda *a: False
B._quest_arts_only = lambda conn: False

c, efo = make_conn()
strs = [json.dumps([1]), json.dumps([efo + 1]), json.dumps(1322134),
        json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c, strs), "龙爪斩应成功"
ps = c.state["pstatus"][str(efo)]
by_id = {int(x["id"]): x for x in ps}
assert int(by_id[102]["left"]) == 99, by_id.get(102)
assert int(by_id[102]["case"]) == 1047, by_id.get(102)
assert int(by_id[120]["left"]) == 99, by_id.get(120)
assert int(by_id[120]["case"]) == 519, by_id.get(120)
assert by_id[120]["params"][:3] == [99, 2, 20], by_id[120]
_flat, _pct = B._attr_mods(c, efo)
assert _pct.get(7) == -20, (_flat, _pct)
print("D1/D2 OK：炎伤 102 / DEF DOWN 120 各 99 回合，DEF -20%")

it = last_infos(c)[0]["attackees_info"][str(efo)]
ids = [int(s["status"]["id"]) for s in it.get("status") or []]
assert 102 in ids and 120 in ids, ids
print("D3 OK：攻击包 status =", ids)
print("ALL OK（132211 debuff）")
