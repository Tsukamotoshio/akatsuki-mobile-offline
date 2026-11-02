# -*- coding: utf-8 -*-
"""wa285 自测：战斗训练序章所有关卡敌人 HP 减半（服务器账本 + 客户端 224）。

2026-10-26 用户："战斗训练序章所有关卡的血量减少一半"。
实现：
  * training_tuning 对 book0 chapter0 的 trigger（70001-70210）把 hps ×0.5，
    保留官方编成/人数/其它属性；
  * 开场 115 后 battle.apply_prologue_training_hp 推 224 MaxHp/Hp，
    并同步 role_hp / role_hp_max / role_hp_initial / role_hp_base_max /
    mob_hp，避免界面与服务器账本不一致。

覆盖：
  P1 70001 roster：120/15 → 60/8（7.5 四舍五入 8），编成不变
  P2 70101 单怪 ×2：10/10 → 5/5
  P3 115 同步：224 包顺序/数值、账本全对齐
  P4 幂等：第二次调用不再推包
  P5 非序章训练（第一章）不套用减半
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import design as D          # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def spec_of(trigger):
    row = D.trigger(int(trigger)) or {}
    mg = int(row.get("_aBattleMobGroup") or 0)
    scene = int(row.get("_aBattleScene") or 0)
    return B.trigger_mob_spec(FakeConn(), mg, scene, int(trigger))


# ---- P1 roster：70001 序章バトル1 ----
s1 = spec_of(70001)
assert s1["roles"] == [310011, 100101], s1["roles"]
assert s1["hps"] == [60.0, 8.0], s1["hps"]
assert s1.get("tuned") == "prologue" and s1.get("train_prologue_hp") is True
assert s1.get("hp_override") is True
print("P1 OK：70001 编成 2 只不变，HP 120/15 → 60/8")

# ---- P2 单怪 ×2：70101（困难） ----
s2 = spec_of(70101)
assert s2["hps"] == [5.0, 5.0], s2["hps"]
print("P2 OK：70101 单怪 ×2，HP 10/10 → 5/5")

# ---- P3 开场 115 后的客户端/账本同步 ----
c = FakeConn({
    "deploy": [201], "team_sub": [],
    "battle_mobs": dict(s1),
    "role_hp": [300, 120, 15],
    "role_hp_max": [300, 120, 15],
    "role_hp_initial": [300, 120, 15],
    "role_hp_base_max": [300, 120, 15],
})
assert B.apply_prologue_training_hp(c) is True
assert c.state["mob_hp"] == [60.0, 8.0], c.state["mob_hp"]
for key in ("role_hp", "role_hp_max", "role_hp_initial", "role_hp_base_max"):
    assert c.state[key] == [300, 60, 8], (key, c.state[key])
_hp224 = [x for x in c.pushes
          if x[1] and x[1][0] and x[1][0][0] == 224]
assert [x[3][0] for x in _hp224] == [[1, 2, 60], [1, 1, 60],
                                     [2, 2, 8], [2, 1, 8]], _hp224
assert c.state.get("prologue_training_hp_applied") is True
print("P3 OK：115 后 224 MaxHp/Hp = 60/8，账本全对齐")

# ---- P4 幂等：同一场只同步一次 ----
_n = len(c.pushes)
assert B.apply_prologue_training_hp(c) is False
assert len(c.pushes) == _n
print("P4 OK：第二次调用不再推 224")

# ---- P5 非序章训练不套用 ----
s5 = spec_of(71001)          # 第一章（已是 6 只强化编成）
c5 = FakeConn({
    "deploy": [201], "team_sub": [],
    "battle_mobs": dict(s5),
    "role_hp": [300] + [35000] * 6,
    "role_hp_max": [300] + [35000] * 6,
    "role_hp_initial": [300] + [35000] * 6,
})
assert not s5.get("train_prologue_hp")
assert B.apply_prologue_training_hp(c5) is False
assert not c5.pushes
print("P5 OK：第一章训练不套用序章 HP 减半")

print("ALL OK（wa285 序章训练 HP 减半）")
