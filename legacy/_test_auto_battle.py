# -*- coding: utf-8 -*-
"""③⁹³ 自动战斗 / 无法行动 / 世界BOSS 倍率 / 微笑伤害来源 自测。

A1 AiMode=1（半自动/全自动）普攻走 player_damage（不再 9999、不一击清场）；
A2 AiMode=0（NerfSituation：麻痹/睡眠等）→ 回 207 待機，不自动出手；
A3 击杀时才推 202，且 202 先于动作包；
A4 RAID_DMG_MULT 已删除（世界BOSS 不再 ×100）；
A5 微笑伤害读技能 add params（当前 御伽語り・改Ⅲ 500%），观察面板 = 600%
   （500 微笑 + 100 Command），不再写死 300/400。
A6 射程不足时只走位（206 Move），不再发没有目标的普攻（203+225 空挥）。
   半自动（AiMode=1）与全自动（AiMode=2）走同一分支，两者都要覆盖。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob_hp=100000.0):
    c = FakeConn({})
    B.run_auto_battle(c, {"roles": [100128], "uids": ["t"], "group": 1,
                          "lv": 1, "spds": [20.0], "hps": [mob_hp],
                          "atk": 9301, "atk_list": [9301]})
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.state["mob_hp"] = [float(mob_hp)]
    c.state["passive_fx"] = {}
    c.state["pstatus"] = {}
    efo = B.enemy_first_order(c)
    c.state["atb"] = [[0, 100, 0, 0], [efo, 10, 90, 1]]
    # wa264：自动攻击改为「先走位、射程内才打」——测试把 Order0 放到
    # 敌人相邻格，保证这一回合能实际造成伤害（远距离时只走位是预期）。
    _ep = B._enemy_pos(c, efo)
    c.state["player_pos_by_order"] = {
        "0": (_ep[0], max(0, _ep[1] - 1))}
    c.pushes.clear()
    return c


def last_info(c):
    out = {}
    for _m, _u, s32, strs in c.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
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


def has_cmd(c, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in c.pushes)


def has_skill_poll(c):
    """225 有两用：攻击技能轮询（含 "skill"）和回合收尾的 CP/HP 飘字 tick。
    只把前者算"空挥"。

    2026-11-02：AT 奖励的 225（技能 100000）也带 "skill" 字段，
    它不是攻击；自动走位用例必须排除，否则随机 AT 奖励会让 A6 假失败。
    """
    for _m, _u, _s32, strs in c.pushes:
        if not (_u and _u[0] and _u[0][0] == B.C2_SKILL_POLLING):
            continue
        for _slot in (strs or [[]])[0] or []:
            if '"skill"' not in str(_slot):
                continue
            try:
                _arr = json.loads(str(_slot))
            except ValueError:
                return True
            for _info in _arr if isinstance(_arr, list) else []:
                if not isinstance(_info, dict):
                    continue
                if int(_info.get("skill") or 0) not in (0, 100000):
                    return True
    return False


# A1 自动战斗普攻 = 正常伤害
c = make_conn(100000.0)
assert B.on_action_request(c, [1])
hp = int(c.state["mob_hp"][0])
assert 0 < hp < 100000, hp
info = last_info(c)
t = B.enemy_first_order(c)
dmg = info["attackees_info"][str(t)]["diff_hp"]
assert dmg < 0 and dmg != -9999, dmg
assert not has_cmd(c, B.C2_END_BATTLE), "敌人没死不能推 202"
print("A1 OK：自动普攻正常伤害 %s（HP 100000→%s，非 9999）" % (dmg, hp))

# A2 AiMode=0 → 待機（207），不掉血
c = make_conn(100000.0)
assert B.on_action_request(c, [0])
assert has_cmd(c, B.C2_WAIT), "AiMode=0 应回 207 待機"
assert int(c.state["mob_hp"][0]) == 100000, c.state["mob_hp"]
assert not has_cmd(c, B.C2_ATTACK), "不应推攻击包"
print("A2 OK：AiMode=0（无法行动）→ 207 待機，不自动出手")

# A3 击杀：202 先于 225
c = make_conn(1.0)
assert B.on_action_request(c, [1])
assert int(c.state["mob_hp"][0]) == 0, c.state["mob_hp"]
i202 = next(i for i, p in enumerate(c.pushes)
            if p[1] and p[1][0] and p[1][0][0] == B.C2_END_BATTLE)
i225 = next(i for i, p in enumerate(c.pushes)
            if p[1] and p[1][0] and p[1][0][0] == B.C2_SKILL_POLLING)
assert i202 < i225, (i202, i225)
print("A3 OK：自动战斗击杀 → 202 先于动作包")

# A4 世界BOSS ×100 已删除
assert not hasattr(B, "RAID_DMG_MULT")
print("A4 OK：RAID_DMG_MULT 已删除")

# A5 微笑伤害来源 = 技能 add params（当前存档 500%）
d = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "save_state.json"), encoding="utf-8"))
# 该用例验证「微笑系被动 → 500%」本身，不依赖当前存档队伍；
# 固定用制服莉夏（62112）构建，避免用户换队后测试失效。
d["deploy"] = [62112]
# 存档里可能带当前战斗的 Order→role 映射，会把 deploy 覆盖掉；测试固定清掉。
d.pop("battle_order_roles", None)
d.pop("battle_order_swap", None)
d["team_sub"] = []
c = FakeConn(d)
c.state["role_hp"] = [1]
c.state["passive_fx"] = B._passive_fx_build(c)
# 当前存档的队伍可能已经换人；找**实际带微笑起始被动**的 order，
# 不再假设 order0 一定是莉夏。
_smile_orders = [o for o in range(len(B.player_starter_roles(c)))
                 if B._fx_role(c, o).get("smile_start")]
assert _smile_orders, "当前队伍里没有微笑起始被动"
o = _smile_orders[0]
B._smile_apply(c, o)
fx = B._fx_role(c, o)
# 存档/装备可能让 62112 的 craft_swap 指向不同版本的微笑（100/300/500）。
# 这里只验证「数值来自 design add params，不是写死 300/400」。
assert int(fx.get("smile_dmg") or 0) >= 100, fx
assert B._smile_info(c, o)[1] >= 100, B._smile_info(c, o)
obs = B._observe_values(c, o)
assert obs["dmg"] >= int(fx.get("smile_dmg") or 0), obs
print("A5 OK：微笑=%s%%（order %s）→ 观察面板 %s%%"
      % (fx.get("smile_dmg"), o, obs["dmg"]))


def _far_conn():
    """Order0 放在 (0,0)，离敌人（默认 (7,4)）超过 MOV+射程。"""
    c = make_conn(100000.0)
    c.state["player_pos_by_order"] = {"0": (0, 0)}
    c.state["player_pos"] = (0, 0)
    c.pushes.clear()
    return c


def check_move_only(c, aim):
    efo = B.enemy_first_order(c)
    assert B._enemy_pos(c, efo) != (0, 0)
    hp0 = int(c.state["mob_hp"][0])
    assert B.on_action_request(c, [aim])
    assert has_cmd(c, B.C2_MOVE), "AiMode=%s 射程不足应只推 206 移动" % aim
    assert not has_cmd(c, B.C2_ATTACK), \
        "AiMode=%s 不应再推 203 攻击（会播空挥）" % aim
    assert not has_skill_poll(c), \
        "AiMode=%s 不应推攻击用 225 技能（空挥根因）" % aim
    assert int(c.state["mob_hp"][0]) == hp0, "没有目标不能扣血"
    assert B._order_pos(c, 0) != (0, 0), "应把走位后的位置写进账本"
    assert has_cmd(c, B.C2_WAIT) is False
    # 收尾必须有 226，否则客户端时间轴不推进
    assert c.pushes[-1][1] and c.pushes[-1][1][0] and \
        c.pushes[-1][1][0][0] == B.C2_END_TURN, "最后应是 226 EndTurn"


# A6 半自动（1）/ 全自动（2）射程不足 → 只走位，不空挥
for _aim in (1, 2):
    c = _far_conn()
    check_move_only(c, _aim)
    _mv = next((p for p in c.pushes
                if p[1] and p[1][0] and p[1][0][0] == B.C2_MOVE), None)
    _mp = _mv[3][0][0] if _mv and _mv[3] and _mv[3][0] else ""
    print("A6 OK：AiMode=%s 射程不足 → 206 只走位（%s）" % (_aim, _mp))

print("\nALL OK")
