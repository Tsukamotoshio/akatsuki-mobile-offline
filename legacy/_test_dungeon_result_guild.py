# -*- coding: utf-8 -*-
"""结算面板 + 105xx 报告流 + 公会全类 BUFF 自测（2026-10-17 wa65）。

覆盖：
  D1 クリアボーナス的 +N = BC（不是耀晶片）：_bc_summary / push_reward；
     撤退仍用 _gem_summary（耀晶片总数）。
  D2 result_payload 战果如实：お宝 已发现/总数、ボス早期、ノーコン、
     戦闘不能（不再恒达成）。
  D3 105xx 摸球只推步骤、任务留到公会「報告」（258）才完成；奖励不重复发。
  D4 公会 経験技術(5660x)/セピス技術(566xx)/低減系(563xx) 数据解析。
  D5 低減系 proc：敌方 STR-25% → 敌方伤害 ×0.75；3 回合后清除。
  D6 battle_reward：战斗经验 +N% / 击破时全セピス +N。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B          # noqa: E402
import currency as CUR      # noqa: E402
import dungeon as DU        # noqa: E402
import handlers as H        # noqa: E402
import quests as Q          # noqa: E402
import rewards as RW        # noqa: E402
import rpc_ids as R         # noqa: E402

Q.persist = lambda conn: None

HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def find(c, cmd, mod=None):
    for x in reversed(c.pushes):
        if (mod is None or x[0] == mod) and x[1] and x[1][0] \
                and x[1][0][0] == cmd:
            return x
    return None


def find259(c):
    for x in reversed(c.pushes):
        if x[0] == R.C_DUNGEON and x[2] and x[2][0] and x[2][0][0] == 259:
            return x
    raise AssertionError("缺 259")


# ---- D1 クリアボーナス +N = BC / 撤退 = 耀晶片 --------------------------
LOOT = {"currency": {"1": 25, "32": 126, "33": 291, "34": 265,
                     "35": 243, "36": 143, "37": 115, "38": 128}}
c = FakeConn({"dungeon_loot": copy.deepcopy(LOOT)})
assert DU._bc_summary(c) == (1, 25), DU._bc_summary(c)
gem_status, gem_count = DU._gem_summary(c)
assert (gem_status, gem_count) == (1, 1311), (gem_status, gem_count)
c2 = FakeConn({"dungeon_loot": copy.deepcopy(LOOT)})
DU.push_reward(c2, DU.GAME_SUCCESS, section_id=5043, rank="B")
a2 = find259(c2)[2][1]
assert a2[3] == 1 and a2[8] == 25, a2     # 通关：BC 25（不是 1311）
c3 = FakeConn({"dungeon_loot": copy.deepcopy(LOOT)})
DU.push_reward(c3, DU.GAME_RETREAT, section_id=5043, rank="D")
a3 = find259(c3)[2][1]
# ③⁷⁹j（2026-10-17 用户："撤退的时候耀晶片还是显示在这里"）：撤退不再显示
# 耀晶片（撤销 ③⁷⁷k）——cashGetStatus/cashCount = 0/0。
assert a3[3] == 0 and a3[8] == 0, a3
print("D1 通关 +BC25 / 撤退 不显示耀晶片(0/0) OK")

# ---- D2 result_payload 战果如实 ------------------------------------------
c4 = FakeConn({"dungeon_section": 5043, "dungeon_instance": 14})
floors = DU.floors_of(c4)
c4.state["dungeon_floor_idx"] = len(floors) - 1
dead, used = {}, {}
n_mob = n_salv = n_break = 0
for fl in floors:
    its = DU.FLOOR_INTERACTS.get(fl) or {}
    for u, it in its.items():
        k = int(it.get("kind") or 0)
        if k == DU.KIND_MOB:
            dead.setdefault(fl, []).append(u)
            n_mob += 1
        elif k == DU.KIND_SALVAGE:
            n_salv += 1
        elif k == DU.KIND_BREAKBOX:
            n_break += 1
    # 只采 1 个采掘、14 个破坏箱（复刻用户那一局）
    sal = [u for u, it in its.items()
           if int(it.get("kind") or 0) == DU.KIND_SALVAGE][:1]
    brk = [u for u, it in its.items()
           if int(it.get("kind") or 0) == DU.KIND_BREAKBOX][:14]
    if sal or brk:
        used[fl] = sal + brk
c4.state["dead_mobs"] = dead
c4.state["used_interacts"] = used
c4.state["dungeon_ko"] = 1
c4.state["dungeon_continue"] = 1
c4.state["dungeon_boss_turns"] = 2
rank4, rj4, _ = DU.result_payload(c4)
d4 = json.loads(rj4)
assert d4["50"] == [n_mob, n_mob], d4["50"]
assert d4["51"] == [n_salv, 1], d4["51"]
assert d4["53"] == [1, 1], d4["53"]       # Boss 2 回合（≤15）
assert d4["54"] == [1, 0], d4["54"]       # 续过关
assert d4["55"] == [1, 0], d4["55"]       # 有战斗不能
# 2026-11-01 用户第 10 条：破坏箱不计入评价 —— 采掘 1/4、怪全清
# → rate=(6+1)/(6+4)=0.7 → A（有 KO 只封顶 S→A；旧口径把 14 个破坏箱
# 算进分母才对出 B）。
assert rank4 == "A", (rank4, d4)
print("D2 战果如实：怪%s/%s 宝1/%s ボス1/1 ノーコン失败 无伤失败 -> A"
      "（破坏箱 %d 个不计）" % (n_mob, n_mob, n_salv, n_break))

# ---- D3 105xx：摸球 ≠ 完成，等公会报告 ----------------------------------
c5 = FakeConn({"quests": {}, "items": {}, "currencies": {}})
Q.start(c5, 10506)
assert Q.pending_of(c5, 10506) == 1
DU._finish_explore_quest(c5, 10506)
assert Q.status(c5, 10506) == 3, c5.state.get("quests")
assert Q.pending_of(c5, 10506) == 0
assert Q.completed_of(c5, 10506) == 2
assert not Q.done(c5, 10506)
# 公会「報告」（258）→ 完成；奖励标记 → 不重复发
c5.state["quest_reward_paid"] = [10506]
H.h_quest(c5, [[258], [10506]], [], [], [])
assert Q.done(c5, 10506), c5.state.get("quests")
assert not c5.state.get("quest_reward_paid")
print("D3 摸球 -> 等报告（status3/2步）-> 258 完成且不重复发奖励 OK")

# ---- D4 公会全类技能解析 -------------------------------------------------
c6 = FakeConn(copy.deepcopy(real))
g6 = c6.state.setdefault("guild", {})
b6 = g6.setdefault("builds", {})
b6["23"] = {"lv": 1, "xp": 0, "active": True}   # 経験技術 → 56601 +2%
b6["24"] = {"lv": 1, "xp": 0, "active": True}   # セピス技術 → 56606 全1
b6["12"] = {"lv": 1, "xp": 0, "active": True}   # 低減STR → 56301
bonus6 = B._guild_battle_bonus(c6)
assert abs(bonus6["exp_pct"] - 2.0) < 1e-6, bonus6
assert abs(bonus6["sepith_chance"] - 0.5) < 1e-6, bonus6
assert int(bonus6["sepith_amount"]) == 1, bonus6
proc6 = c6.state.get("guild_proc_cfg") or {}
assert "str" in proc6 and abs(proc6["str"]["chance"] - 0.02) < 1e-9, proc6
assert proc6["str"]["value"] == 25 and proc6["str"]["status"] == 117, proc6
print("D4 経験+2%% / セピス50%%×1 / 低減STR 2%%×25 OK")

# ---- D5 低減 proc 效果 / 回合清除 ----------------------------------------
c7 = FakeConn(copy.deepcopy(real))
c7.state["battle_mobs"] = {"roles": [21], "uids": ["mob-local-1"],
                           "spds": [10.0]}
c7.state["guild_proc_cfg"] = {"str": {"chance": 1.0, "value": 25,
                                      "status": 117, "params": [3, 2, 25]}}
c7.state["guild_proc_window"] = 3
fired = B.guild_proc_tick(c7)
assert fired, fired
assert B._guild_debuff(c7, "str") == 25
assert abs(B._guild_enemy_out_mult(c7, magic=False) - 0.75) < 1e-9
p513 = [x for x in c7.pushes if x[0] == R.C_STATUS
        and x[1] and x[1][0][0] == 513]
assert p513 and json.loads(p513[-1][3][0][0])["uid"] == "mob-local-1", p513
# 停止再判定 → 3 回合后清除
c7.state["guild_proc_cfg"] = {}
c7.state["guild_proc_window"] = 0
for _ in range(3):
    B.guild_proc_tick(c7)
assert B._guild_debuff(c7, "str") == 0
assert not c7.state.get("guild_debuff")
assert any(x[0] == R.C_STATUS and x[1] and x[1][0][0] == 514
           for x in c7.pushes), "应推 514 清敌方 status"
print("D5 低減 STR-25%%：敌方伤害 ×0.75，3 回合后 514 清除 OK")

# ---- D6 battle_reward：经验 +% / 全セピス --------------------------------
c8 = FakeConn(copy.deepcopy(real))
c8.state["battle_mobs"] = {"roles": [21], "lv": 5}
c8.state["guild_bonus"] = {"exp_pct": 10.0, "sepith_chance": 1.0,
                           "sepith_amount": 2}
c8.state.pop("battle_rewarded", None)
base_exp = RW.enemy_provide_exp(21, 5)
assert base_exp > 0, base_exp
rw = RW.battle_reward(c8)
assert rw["exps"]["0"][0]["exp"] == int(round(base_exp * 1.1)), \
    (base_exp, rw["exps"])
for t in range(32, 39):
    assert int(rw["sepiths"].get(str(t), 0)) >= 2, (t, rw["sepiths"])
print("D6 战斗经验 ×1.1 / 全セピス +2 OK")

print("ALL OK")
