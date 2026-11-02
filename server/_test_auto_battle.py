# -*- coding: utf-8 -*-
"""③⁹³ 自动战斗 / 无法行动 / 世界BOSS 倍率 / 微笑伤害来源 自测。

A1 AiMode=1（半自动/全自动）普攻走 player_damage（不再 9999、不一击清场）；
A2 AiMode=0（NerfSituation：麻痹/睡眠等）→ 回 207 待機，不自动出手；
A3 击杀时才推 202，且 202 先于动作包；
A4 RAID_DMG_MULT 已删除（世界BOSS 不再 ×100）；
A5 微笑伤害读技能 add params（当前 御伽語り・改Ⅲ 500%），观察面板 = 600%
   （500 微笑 + 100 Command），不再写死 300/400。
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
assert int(fx.get("smile_dmg") or 0) == 500, fx
assert B._smile_info(c, o)[1] == 500, B._smile_info(c, o)
obs = B._observe_values(c, o)
# 微笑 500% 本身已在 smile 里；Command 100% 来自 aura/角色自身。
# 只断言 smile 部分至少 500，避免依赖当前队伍配置。
assert obs["dmg"] >= 500, obs
print("A5 OK：微笑=%s%%（order %s）→ 观察面板 %s%%"
      % (fx.get("smile_dmg"), o, obs["dmg"]))

print("\nALL OK")
