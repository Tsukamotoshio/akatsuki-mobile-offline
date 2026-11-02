# -*- coding: utf-8 -*-
"""AT 时间轴 v2 + AT 奖励（2026-10-17 wa66）。

覆盖：
  A1 role_attrs 复刻客户端属性（实机日志 Order 0：Spd 95 / MaxHp 24033）。
  A2 _advance_atb 与客户端 CalcDelay 同一公式 + 归一化；时间轴 id/delay 一致。
  A3 Rush（case 21）：tarry=0 → 连动。
  B  _next_at_bonus：弹队首、补队尾；on_turn_start 语义。
  C  AT 奖励效果：HP/CP/EP 回复走 224；Critical/Guard/即死旗标。
  D  attack_info：is_main_skill / is_critical / is_guard 字段。
"""
import copy
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B          # noqa: E402
import role_attrs as RA     # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def attr_push(c, order, attr):
    for _mod, u32, s32, _st in reversed(c.pushes):
        if u32 and u32[0] and u32[0][0] == B.C2_ATTR_UPDATE \
                and s32 and s32[0][:2] == [order, attr]:
            return s32[0][2]
    return None


HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(io.open(os.path.join(HERE, "save_state.json"),
                         encoding="utf-8"))

# ---- A1 role_attrs：客户端实机值 ----
# ⚠️ 这组数值会随玩家的实机装备/强化变化（2026-10-27 用户换装后
# Spd 95 / MaxHp 24741）。这里只验证公式能算出合理量级，不再钉死快照，
# 否则每次换装备都会误报。精确数值由 role_attrs 的其它用例覆盖。
c0 = FakeConn(real)
lv = ((real.get("role_lv") or {}).get("role-local-62112") or {}).get("lv")
a0 = RA.player_attrs(c0, 62112)
if lv == 40:
    assert a0 and 20000 <= a0[2] <= 30000, a0
    assert 50 <= a0[10] <= 120, a0
    print("A1 OK：role 62112 Lv40 → Spd %s / MaxHp %s（当前装备快照）"
          % (a0[10], a0[2]))
else:
    print("A1 SKIP：62112 当前 Lv=%s（实机核对值是 Lv40）→ Spd=%s MaxHp=%s"
          % (lv, a0 and a0[10], a0 and a0[2]))

# 客户端公式：CalcDelay(30, 95) = floor(30*100/95) = 31
assert RA.calc_delay(30, 95) == 31
assert RA.calc_delay(20, 15) == 133
assert RA.calc_delay(0, 95) == 0

# ---- A2 ATB 推进 / 归一化 ----
c2 = FakeConn({"atb": [[0, 95, 0, 0], [1, 15, 100, 1], [2, 15, 100, 2]],
               "at_bonus_queue": [2, 2, 2, 2]})
B._advance_atb(c2, 0, 30)
assert [u[2] for u in c2.state["atb"]] == [0, 69, 69], c2.state["atb"]
ti = B._timeline_infos(c2.state["atb"])["timeline_infos"]
assert ti["0"] == {"order": 0, "id": 1, "delay": 0}, ti
assert ti["1"]["delay"] == 69 and ti["2"]["delay"] == 69, ti
# 敌人出手 30 tarry：15 Spd → +200；它当前 delay 69 → 269
B._advance_atb(c2, 1, 30)
assert c2.state["atb"][1][2] == 69 + 200, c2.state["atb"]
assert B._atb_order(c2)[0] == 0
print("A2 OK：CalcDelay + 归一化 + 时间轴 id/delay 与客户端一致")

# ---- A3 Rush（case 21）：tarry 0 → 连动 ----
c3 = FakeConn({"atb": [[0, 95, 0, 0], [1, 15, 100, 1]],
               "at_bonus_queue": [109, 2, 2, 2]})
B._advance_atb(c3, 0, 30)
assert c3.state["atb"][0][2] == 0, c3.state["atb"]
assert B._atb_order(c3)[0] == 0, B._atb_order(c3)
print("A3 OK：Rush（NoDelay）出手后仍为队首（连动 2 次）")

# ---- B 队列弹首补尾 / on_turn_start ----
c4 = FakeConn({"at_bonus_queue": [3, 5, 7, 8]})
d4 = B._next_at_bonus(c4)
assert c4.state["at_bonus_queue"][:3] == [5, 7, 8], c4.state["at_bonus_queue"]
assert d4["id"] == c4.state["at_bonus_queue"][3], d4
assert B._at_bonus_data(3)["on_turn_start"] is True       # HP 回复
assert B._at_bonus_data(109)["on_turn_start"] is True     # Rush
assert B._at_bonus_data(111)["on_turn_start"] is False    # Critical
assert B._at_bonus_data(251)["on_turn_start"] is False    # Guard
print("B OK：AT 奖励队列弹首补尾 + on_turn_start 语义")

# ---- C 奖励效果（HP/CP/EP 走 224；Critical/Guard/即死旗标）----
s = copy.deepcopy(real)
s["role_hp"] = [4000]
s["role_hp_max"] = [5000]
s["role_ep"] = {0: 50}
s["cp"] = {0: 100}
s["atb"] = [[0, 95, 0, 0], [1, 15, 100, 1]]
c5 = FakeConn(s)
# HP 10%
s["at_bonus_queue"] = [3, 2, 2, 2]
B._at_bonus_begin(c5, 0)
assert s["role_hp"][0] == 4500, s["role_hp"]
assert attr_push(c5, 0, 1) == 4500
# EP 50%（id 6 → icon 1102 蓝心 = EP；③⁷⁹d 修正）
s["at_bonus_queue"] = [6, 2, 2, 2]
B._at_bonus_begin(c5, 0)
mx_ep = B._max_ep(c5, 0)
assert s["role_ep"][0] == min(
    mx_ep, 50 + max(1, mx_ep * 50 // 100)), (mx_ep, s["role_ep"])
assert attr_push(c5, 0, 3) == s["role_ep"][0]
# CP 10（id 7 → icon 1103 绿心 = CP；平值）
s["at_bonus_queue"] = [7, 2, 2, 2]
B._at_bonus_begin(c5, 0)
assert s["cp"][0] == 110, s["cp"]
assert attr_push(c5, 0, 5) == 110
# Critical → 旗标；下一回合换成 Guard 时清掉
s["at_bonus_queue"] = [111, 2, 2, 2]
B._at_bonus_begin(c5, 0)
assert B._at_bonus_flag(c5, 0, "at_crit_actor")
s["at_bonus_queue"] = [251, 2, 2, 2]
B._at_bonus_begin(c5, 0)
assert not B._at_bonus_flag(c5, 0, "at_crit_actor")
assert B._at_bonus_flag(c5, 0, "at_guard")
# 即死
s["at_bonus_queue"] = [110, 2, 2, 2]
B._at_bonus_begin(c5, 0)
assert B._at_bonus_flag(c5, 0, "at_death_actor")
print("C OK：HP/CP/EP 回复（224）+ Critical/Guard/即死旗标与回合清理")

# ---- E ③⁷⁹b：109 回合开始 → 回复演出包（血条动画）+ 出手时不重复加血 ----
sE = copy.deepcopy(real)
sE["role_hp"] = [4000]
sE["role_hp_max"] = [5000]
sE["cp"] = {0: 100}
sE["atb"] = [[0, 95, 0, 0], [1, 15, 100, 1]]
sE["at_bonus_queue"] = [3, 2, 2, 2]
sE["at_bonus_turn_seq"] = 0
cE = FakeConn(sE)
infos = B._at_bonus_turn_start(cE)
assert len(infos) == 1, infos
iE = infos[0]
assert iE["skill"] == B.AT_BONUS_SKILL == 100000, iE["skill"]  # 原版 AT 技能
assert iE["attackees_info"]["0"]["show_hp_diff"] is True, iE
assert iE["attackees_info"]["0"]["diff_hp"] == 500, iE      # 5000 的 10%
# ③⁷⁹h：HP10 → status 901（fx=6 atbonus 小光效），且 513 先入池
assert iE["attackees_info"]["0"]["status"][0]["status"]["id"] == 901, iE
sts = [s for _m, u32, _s32, s in cE.pushes
       if u32 and u32[0] and u32[0][0] == 513]
assert sts and json.loads(sts[-1][0][0])["status"]["id"] == 901, cE.pushes
assert sE["pstatus"]["0"][-1]["id"] == 901, sE.get("pstatus")
assert iE["roles_data_update"]["role_update"]["0"]["hp"] == 4500, iE
assert sE["role_hp"][0] == 4500, sE["role_hp"]
# 同一回合重复 109（resume 等）不重复回复
assert B._at_bonus_turn_start(cE) == [], "重复 109 不应二次回复"
assert sE["role_hp"][0] == 4500
# 出手时 _at_bonus_begin 看到 done → 跳过（不会再加 500）
B._at_bonus_begin(cE, 0)
assert sE["role_hp"][0] == 4500, ("出手时不应重复加血", sE["role_hp"])
# CP 奖励（id 7 = 绿心）同样走演出包
sE["at_bonus_queue"] = [7, 2, 2, 2]
sE["at_bonus_turn_seq"] = 1
sE.pop("at_bonus_applied", None)
infos2 = B._at_bonus_turn_start(cE)
assert infos2 and infos2[0]["skill"] == B.AT_BONUS_SKILL, infos2
assert infos2[0]["attackees_info"]["0"]["diff_cp"] == 10, infos2
assert infos2[0]["attackees_info"]["0"]["status"][0]["status"]["id"] == 905, infos2
assert sE["cp"][0] == 110, sE["cp"]
# EP 奖励（id 5 = 蓝心）：EP=百分比，先把 EP 压到 50 再测
sE["role_ep"] = {0: 50}
sE["at_bonus_queue"] = [5, 2, 2, 2]
sE["at_bonus_turn_seq"] = 2
sE.pop("at_bonus_applied", None)
mx_epE = B._max_ep(cE, 0)
infos3 = B._at_bonus_turn_start(cE)
assert infos3 and infos3[0]["skill"] == B.AT_BONUS_SKILL, infos3
assert infos3[0]["attackees_info"]["0"]["status"][0]["status"]["id"] == 903, infos3
heal_epE = max(1, mx_epE * 10 // 100)
assert infos3[0]["attackees_info"]["0"]["diff_ep"] == heal_epE, infos3
assert sE["role_ep"][0] == 50 + heal_epE, sE["role_ep"]
# ③⁷⁹f：已满也要发演出包并**飘 0**（不改数值）
sE["role_hp"] = [5000]
sE["role_hp_max"] = [5000]
sE["at_bonus_queue"] = [3, 2, 2, 2]
sE["at_bonus_turn_seq"] = 3
sE.pop("at_bonus_applied", None)
infos4 = B._at_bonus_turn_start(cE)
assert infos4 and infos4[0]["skill"] == B.AT_BONUS_SKILL, infos4
it4 = infos4[0]["attackees_info"]["0"]
assert it4["show_hp_diff"] is True and it4["diff_hp"] == 0, it4
assert not (infos4[0]["roles_data_update"]["role_update"] or {}), infos4
assert sE["role_hp"][0] == 5000
# ③⁷⁹f 用户例子：CP 160 + 50 → 上限 200，应飘 **40**（实际增量）
sE["cp"][0] = 160
sE["at_bonus_queue"] = [8, 2, 2, 2]          # CP50（绿心 1103）
sE["at_bonus_turn_seq"] = 4
sE.pop("at_bonus_applied", None)
infos5 = B._at_bonus_turn_start(cE)
it5 = infos5[0]["attackees_info"]["0"]
assert it5["show_cp_diff"] is True and it5["diff_cp"] == 40, it5
assert sE["cp"][0] == 200, sE["cp"]
# EP 满 → 飘 0
sE["role_ep"] = {0: B._max_ep(cE, 0)}
sE["at_bonus_queue"] = [5, 2, 2, 2]          # EP10（蓝心 1102）
sE["at_bonus_turn_seq"] = 5
sE.pop("at_bonus_applied", None)
infos6 = B._at_bonus_turn_start(cE)
it6 = infos6[0]["attackees_info"]["0"]
assert it6["show_ep_diff"] is True and it6["diff_ep"] == 0, it6
# ③⁷⁹h：行动结束 _status_tick 推 514 解除（doll 上的 fx 由下个攻击包的
# 队尾全量重建清掉——原版也是"身上亮一下"）
cE.pushes.clear()
B._status_tick(cE, 0)
rem = [p for p in cE.pushes
       if p[1] and p[1][0] and p[1][0][0] == 514]
assert rem and rem[-1][1][1][0] in (901, 903, 905), cE.pushes
assert not (cE.state.get("pstatus") or {}).get("0"), cE.state.get("pstatus")
print("E OK：109 演出包（HP/EP/CP 各自技能；满值飘 0 / 160+50 飘 40；"
      "status 901-906 小光效 + 行动结束 514 解除）")

# ---- D attack_info 载荷字段 ----
i1 = B.attack_info(0, 9002, [0], (1, 1), 100, guard_orders={0})
assert i1["attackees_info"]["0"]["is_guard"] is True, i1
i2 = B.attack_info(0, 9002, [1], (1, 1), 100, crit_orders={1},
                   main_skill=True)
assert i2["attackees_info"]["1"]["is_critical"] is True, i2
assert i2["is_main_skill"] is True, i2
i3 = B.attack_info(0, 9002, [1], (1, 1), 100)
assert i3["is_main_skill"] is False, i3
print("D OK：is_main_skill / is_critical / is_guard 载荷")

print("ALL OK")
