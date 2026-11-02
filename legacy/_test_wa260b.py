# -*- coding: utf-8 -*-
"""wa260b：quest 102 窗口 2 的「普攻/战技无效」只针对アーツ教学对象。

battle._quest_arts_only 现按 q102.first_uid 放行第 1 战那只怪（服务器重启/
离开副本后它会重新长出来），并且只对 group 102 / role 100102 生效。
本测直接验伤害路径：
  B1 窗口 2 + 100102 + uid == first_uid → 普攻有伤害；
  B2 窗口 2 + 100102 + uid != first_uid → 普攻 0（仍然弹开）；
  B3 窗口 2 + 100102 + first_uid 那只 → アーツ命中（101 结算）照常有伤害；
  B4 窗口 2 + 100103（非 100102）→ 普攻正常。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B       # noqa: E402
import quests as Q       # noqa: E402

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
    ps = polls(conn)
    if not ps:
        return []
    main, tick = ps[-1]
    raw = tick if (main == "[]" and tick != "[]") else main
    try:
        return json.loads(raw)
    except ValueError:
        return []


def make_conn(first_uid, role=100102):
    c = FakeConn({})
    c.state["deploy"] = list(ROSTER)
    spec = {"roles": [role], "uids": ["t-%s" % role], "group": 1,
            "lv": 1, "spds": [16.0], "hps": [50000.0],
            "atk": 9301, "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = []
    for _k in ("at_crit_actor", "at_guard", "at_death_actor"):
        c.state[_k] = {}
    c.state["dungeon_mob_uid"] = "t-%s" % role
    c.state["q102"] = {"first_uid": first_uid}
    c.pushes.clear()
    return c


def attack(c, caster, skill, tgt, is_spell=False):
    c.pushes.clear()
    strs = [json.dumps([caster + 1]), json.dumps([tgt + 1]),
            json.dumps(skill), json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs, is_spell=is_spell), "on_player_attack 应成功"
    return last_infos(c)[0]


_wo = Q.window_of
Q.window_of = lambda conn, qid: Q.WIN_ARTS
try:
    # B1 第 1 战那只 → 普攻有伤害
    c1 = make_conn("t-100102")
    e1 = B.enemy_first_order(c1)
    info1 = attack(c1, 0, 8012, e1)
    d1 = -int(info1["attackees_info"][str(e1)]["diff_hp"])
    assert d1 >= 1, ("第 1 战怪应可被普攻击伤", d1)
    assert float(c1.state["mob_hp"][0]) == 50000.0 - d1, c1.state["mob_hp"]
    print("B1 OK：窗口 2 第 1 战怪普攻 %d（血 50000→%s）"
          % (d1, c1.state["mob_hp"][0]))

    # B2 别的怪 → 普攻仍被弹开
    c2 = make_conn("t-999999")
    e2 = B.enemy_first_order(c2)
    info2 = attack(c2, 0, 8012, e2)
    d2 = -int(info2["attackees_info"][str(e2)]["diff_hp"])
    assert d2 == 0, ("非第 1 战怪应被弹开", d2)
    assert float(c2.state["mob_hp"][0]) == 50000.0, c2.state["mob_hp"]
    print("B2 OK：窗口 2 其他怪普攻 0（血不动）")

    # B3 第 1 战那只 → アーツ命中（101 结算）照常
    c3 = make_conn("t-100102")
    e3 = B.enemy_first_order(c3)
    assert B.on_player_spell(c3, [1, 180], [json.dumps({"x": 7, "y": 4})])
    info3 = attack(c3, 0, 180, e3, is_spell=False)
    d3 = -int(info3["attackees_info"][str(e3)]["diff_hp"])
    assert d3 >= 1, ("アーツ命中不受限", d3)
    print("B3 OK：窗口 2 第 1 战怪アーツ %d" % d3)

    # B4 非 100102 的考试怪 → 普攻正常
    c4 = make_conn("t-999999", role=100103)
    e4 = B.enemy_first_order(c4)
    info4 = attack(c4, 0, 8012, e4)
    d4 = -int(info4["attackees_info"][str(e4)]["diff_hp"])
    assert d4 >= 1, ("100103 不应被アーツ限定", d4)
    assert float(c4.state["mob_hp"][0]) == 50000.0 - d4, c4.state["mob_hp"]
    print("B4 OK：窗口 2 100103 普攻 %d（血 50000→%s）"
          % (d4, c4.state["mob_hp"][0]))
finally:
    Q.window_of = _wo

print("ALL OK")
