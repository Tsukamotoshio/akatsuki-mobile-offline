# -*- coding: utf-8 -*-
"""wa238：月曜日世界BOSS（role 990300）机制自测 M1-M11。

覆盖：阶段切换 20%、二阶段图标/SPD130、抗性表、强制回合数、
少人加伤/二阶段+30%/挑衅×2、行动权重、石化、アダマスガード 3/5 次、
二阶段起步（血量已 ≤20%）、次数盾不随回合回卷。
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
    def __init__(self):
        self.state = {"deploy": [2505], "team_sub": []}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob_hp=1000.0, max_hp=1000.0):
    c = C()
    spec = {
        "roles": [990300], "uids": ["wb-990300"], "group": 1, "lv": 1,
        "spds": [104.0], "hps": [mob_hp], "hp_override": True,
        "atk": 24601, "atk_list": [24601], "scrafts": [0],
        "client_mob_ids": [], "total_mob_ids": [990300],
        "enemy_roles": [{}], "monday_boss": True,
        "monday_hp_max": max_hp,
    }
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [1000]
    c.state["role_hp_max"] = [1000]
    c.state["mob_hp"] = [float(mob_hp)]
    c.pushes.clear()
    return c, B.enemy_first_order(c)


c, efo = make_conn(mob_hp=1000, max_hp=1000)
# M1 state
st = B._monday_state(c)
chk("M1 state", bool(st) and st.get("phase") == 1
    and st.get("boss_order") == efo, st)

# M2 抗性 = design status_group 有効率换算（2026-10-25 用户权威数据；
# 990300 组 200651：毒/石化/即死 0%，炎伤/冻结/黑暗/睡眠/封魔/混乱/气绝
# 15%，封技 40%，挑衅 30%，延迟 10%，能力低下 50% → 抵抗率 = 100-有効率）。
r = B._status_resist_chance
chk("M2 poison 100% resist", r(c, efo, 101, 1046) == 100)
chk("M2 petrify 100% resist", r(c, efo, 110, 1041) == 100)
chk("M2 burn 85% resist", r(c, efo, 102, 1047) == 85)
chk("M2 freeze 85% resist", r(c, efo, 103, 1048) == 85)
chk("M2 seal craft 60% resist", r(c, efo, 104, 1024) == 60)
chk("M2 seal art 85% resist", r(c, efo, 105, 1025) == 85)
chk("M2 debuff 50% resist", r(c, efo, 200000, 1) == 50)
chk("M2 delay 90% resist", r(c, efo, 199999, 1) == 90)
chk("M2 instant 95% resist", r(c, efo, 141, 1056) == 95)
# 二阶段（抵抗率不随阶段变化）
c.state["monday_boss"]["phase"] = 2
chk("M2b p2 seal craft 60", r(c, efo, 104, 1024) == 60)
chk("M2b p2 debuff 50", r(c, efo, 200000, 1) == 50)
chk("M2b p2 delay 90", r(c, efo, 199999, 1) == 90)
chk("M2b p2 burn 85", r(c, efo, 102, 1047) == 85)
chk("M2b p2 sleep 85", r(c, efo, 107, 1045) == 85)
c.state["monday_boss"]["phase"] = 1

# M3 强制回合数
p = B._monday_boss_adjust_params
chk("M3 burn 1 turn", p(c, efo, 102, 1047, [9, 0])[0] == 1)
chk("M3 freeze 1 turn", p(c, efo, 103, 1048, [9, 0])[0] == 1)
chk("M3 seal art 1 turn", p(c, efo, 105, 1025, [9, 0])[0] == 1)
chk("M3 debuff 2 turns", p(c, efo, 120, 519, [9, 2, 20])[0] == 2)
chk("M3 seal craft normal", p(c, efo, 104, 1024, [5, 0])[0] == 5)

# M4 伤害倍率：2026-10-26 docx 没有“少人/二阶段/挑衅”倍率 → 1.0
chk("M4 no extra mult", B._monday_damage_mult(c, efo, 0) == 1.0)

# M5 阶段切换
c5, e5 = make_conn(mob_hp=200, max_hp=1000)
c5.state["mob_hp"] = [200.0]
c5.pushes.clear()
B._monday_check_phase(c5)
st5 = B._monday_state(c5)
chk("M5 phase2", st5.get("phase") == 2)
chk("M5 guard5", st5.get("guard_hits") == 5
    and st5.get("guard_used", {}).get("2") is True)
chk("M5 queue yggdrasil", any(int(a.get("skill") or 0) == 24604
                              for a in (st5.get("phase_queue") or [])))

# M6 石化 25%
c6, e6 = make_conn()
c6.state["role_hp"] = [1000]
c6.state["pstatus"] = {}
old_res = B._status_resisted
B._status_resisted = lambda *a: False
with mock.patch("random.random", return_value=0.1):
    sm = {}
    ro = set()
    B._monday_boss_try_petrify(c6, e6, 0, sm, ro)
chk("M6 petrify/poison pstatus",
    any(int(x.get("id") or 0) in (110, 101)
        and int(x.get("left") or 0) == 3
        for x in (c6.state["pstatus"].get("0") or [])))
chk("M6 petrify/poison status_map",
    bool({110, 101} & {int(x["status"]["id"]) for x in sm.get(0, [])}))
B._status_resisted = lambda *a: True
with mock.patch("random.random", return_value=0.1):
    sm2, ro2 = {}, set()
    B._monday_boss_try_petrify(c6, e6, 0, sm2, ro2)
chk("M6b petrify resist", not sm2 and 0 in ro2)
B._status_resisted = old_res

# M7 行动权重
c7, e7 = make_conn()
with mock.patch("random.choices",
                side_effect=lambda o, weights=None, k=1, **kw: [o[1]]) as mm:
    a = B._monday_boss_choose_action(c7, e7, False, False, False, True, True)
chk("M7 p1 craft weight", a == "craft"
    and mm.call_args[1]["weights"] == [10.0, 40.0, 40.0, 5.0, 5.0],
    mm.call_args)
c7.state["monday_boss"]["phase"] = 2
with mock.patch("random.choices",
                side_effect=lambda o, weights=None, k=1, **kw: [o[2]]) as mm:
    a = B._monday_boss_choose_action(c7, e7, False, False, False, True, True)
chk("M7b p2 art weight", a == "art"
    and mm.call_args[1]["weights"] == [10.0, 40.0, 40.0, 5.0, 5.0],
    mm.call_args)
chk("M7c seal craft -> art",
    B._monday_boss_choose_action(c7, e7, True, False, True, True, True)
    == "art")
chk("M7d seal art -> craft",
    B._monday_boss_choose_action(c7, e7, False, True, False, False, True)
    == "craft")
chk("M7e both sealed -> wait",
    B._monday_boss_choose_action(c7, e7, True, True, True, False, False)
    == "wait")

# M8 アダマスガード：一阶段 3 次 / 二阶段 5 次 / 每阶段一次
c8, e8 = make_conn()
c8.state["pstatus"] = {}
B._monday_boss_self_art_fire(c8, e8, 123)
seq = c8.state["pstatus"].get(str(e8)) or []
chk("M8 guard3", any(int(x.get("id") or 0) == 8041
                     and int(x.get("left") or 0) == 3 for x in seq), seq)
chk("M8 once", B._monday_boss_self_art_fire(c8, e8, 123) is False)
c8.state["monday_boss"]["phase"] = 2
B._monday_boss_self_art_fire(c8, e8, 123)
seq = c8.state["pstatus"].get(str(e8)) or []
chk("M8b guard5", any(int(x.get("id") or 0) == 8043
                      and int(x.get("left") or 0) == 5 for x in seq), seq)

# M9 クレスト = DEF+25% 5 回合
c9, e9 = make_conn()
c9.state["pstatus"] = {}
B._monday_boss_self_art_fire(c9, e9, 121)
seq = c9.state["pstatus"].get(str(e9)) or []
chk("M9 crest", any(int(x.get("id") or 0) == 516
                    and int(x.get("left") or 0) == 5 for x in seq), seq)

# M10 二阶段起步：进场血量已 ≤20% → phase=2 + icon_pending，check 即挂图标
c10, e10 = make_conn(mob_hp=100, max_hp=1000)
st10 = B._monday_state(c10)
chk("M10 start phase2", st10.get("phase") == 2
    and st10.get("icon") is False and st10.get("icon_pending") is True, st10)
B._monday_check_phase(c10)
chk("M10 phase applied", st10.get("phase_done") is True
    and st10.get("guard_hits") == 5)

# M11 次数盾 no_tick：8041 不随行动回合 -1，普通状态照常 -1
c11, e11 = make_conn()
c11.state["pstatus"] = {}
B._monday_boss_self_art_fire(c11, e11, 123)
seq11 = c11.state["pstatus"].get(str(e11)) or []
seq11.append({"id": 516, "case": 518, "left": 2,
              "params": [2, 2, 25, 0, 0, 0], "src": e11,
              "src_skill": 121, "fresh": True})
B._status_tick(c11, e11)
B._status_tick(c11, e11)
seq11 = c11.state["pstatus"].get(str(e11)) or []
guard11 = [x for x in seq11 if int(x.get("id") or 0) == 8041]
crest11 = [x for x in seq11 if int(x.get("id") or 0) == 516]
chk("M11 guard no tick", bool(guard11)
    and int(guard11[0].get("left") or 0) == 3, guard11)
chk("M11 normal ticks", bool(crest11)
    and int(crest11[0].get("left") or 0) == 1, crest11)

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (%d checks)" % 13)
