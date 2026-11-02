# -*- coding: utf-8 -*-
"""wa252：战斗训练（序章除外）6 只 / 训练+大乱斗数值加强。

2026-10-25 用户：
  1. 战斗训练除序章外，其余章节每一关的敌人数量都设为 6；
  2. 战斗训练和大乱斗的怪物数值太弱，统一加强。

数值表在 servers/training_tuning.py；trigger 归属由 training_events.json
（book0 chapter>=1 = 训练，book2 = 大乱斗）判定。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import design as D          # noqa: E402
import training_tuning as TT  # noqa: E402


class FakeConn:
    def __init__(self):
        self.state = {}
        self.pushes = []
        self.addr = "wa252"

    def push(self, *a, **kw):
        self.pushes.append((a, kw))


def spec_of(trigger):
    conn = FakeConn()
    row = D.trigger(int(trigger)) or {}
    mg = int(row.get("_aBattleMobGroup") or 0)
    scene = int(row.get("_aBattleScene") or 0)
    return B.trigger_mob_spec(conn, mg, scene, int(trigger)), mg


REQ_ATTR = [str(k) for k in list(range(1, 28)) + [31, 32] +
            list(range(41, 50)) + list(range(51, 58))]

# ---- T1 序章：官方编成/人数保持，只把 HP 减半（2026-10-26 用户）----
sp, mg = spec_of(70001)          # 1002 序章 バトル1
assert sp.get("tuned") == "prologue", sp.get("tuned")
assert not sp.get("enemy_roles"), sp.get("enemy_roles")
assert sp["roles"] == [310011, 100101], sp["roles"]
assert sp["hps"] == [60.0, 8.0], sp["hps"]   # 120/15 减半（7.5→8）
assert sp.get("train_prologue_hp") is True
print("T1 OK：序章 trigger 70001 官方 2 只 / HP 减半 %s" % (sp["hps"],))

# ---- T2 第1章普通：6 只 + 数值 ----
sp, mg = spec_of(71001)          # 1102 第1章 バトル1
assert sp.get("tuned") == "training", sp.get("tuned")
assert len(sp["roles"]) == 6, sp["roles"]
assert len(sp.get("enemy_roles") or []) == 6
assert sp["hps"] == [11667.0] * 6, sp["hps"]
assert sp["strs"] == [1500.0] * 6, sp["strs"]
assert sp["spds"] == [45.0] * 6, sp["spds"]
assert sp["lv"] == 1 and sp.get("hp_override") is True
assert len(set(sp["uids"])) == 6
for er in sp["enemy_roles"]:
    a = er["attribute"]
    assert all(k in a for k in REQ_ATTR), [k for k in REQ_ATTR if k not in a]
    assert a["2"] == 11667.0 and a["6"] == 1500.0 and a["10"] == 45.0
    assert er["resume"] is True and er["level"] == 1
print("T2 OK：第1章普通 6 只 / HP11667（1/3） STR1500 SPD45 / enemy_roles 全属性")

# ---- T3 第1章 extra：难度倍率 + HP 1/3 ----
sp, mg = spec_of(71201)          # 1181 第1章 extra バトル1
assert sp["hps"] == [17500.0] * 6, sp["hps"]
assert sp["strs"] == [2250.0] * 6, sp["strs"]
assert sp["spds"] == [53.0] * 6, sp["spds"]
print("T3 OK：第1章 extra 6 只 / HP52500 STR2250 SPD53")

# ---- T4 第8章普通：终章数值 ----
sp, mg = spec_of(78001)          # 1802 第8章 バトル1
assert len(sp["roles"]) == 6
assert sp["hps"] == [130000.0] * 6, sp["hps"]
assert sp["strs"] == [3600.0] * 6, sp["strs"]
assert sp["spds"] == [65.0] * 6, sp["spds"]
print("T4 OK：第8章普通 6 只 / HP130000 STR3600 SPD65")

# ---- T5 大乱闘：阵容保持 2 人，BOSS 加强 ----
sp, mg = spec_of(80111)          # 3011 第1章
assert sp.get("tuned") == "royale", sp.get("tuned")
assert len(sp["roles"]) == 2, sp["roles"]
assert sp["hps"] == [135000.0, 90000.0], sp["hps"]
assert sp["strs"] == [3500.0, 2800.0], sp["strs"]
assert sp["spds"] == [55.0, 55.0], sp["spds"]
assert len(sp.get("enemy_roles") or []) == 2
print("T5 OK：大乱闘第1章 2 人（BOSS HP135000 / 協力者 90000）")

# ---- T6 大乱闘第6章 5 人编成 ----
sp, mg = spec_of(80168)          # 3068 第6章
assert len(sp["roles"]) == 5, sp["roles"]
assert sp["hps"][0] == 225000.0, sp["hps"]
assert sp["hps"][1:] == [150000.0] * 4, sp["hps"]
assert sp["strs"][0] == 5000.0 and sp["strs"][1] == 4000.0
print("T6 OK：大乱闘第6章 5 人（BOSS 225000/5000，其余 150000/4000）")

# ---- T7 普通剧情 trigger 不受影响 ----
sp, mg = spec_of(60001)
assert sp.get("tuned") is None
print("T7 OK：剧情 trigger 60001 不受训练/大乱闘调整影响")

# ---- T8 难度表：同章节内 普通<困难<extra；普通难度跨章递增 ----
last_n = None
for ch in range(1, 9):
    t0 = TT._tier("training", ch, 0)
    t1 = TT._tier("training", ch, 1)
    t2 = TT._tier("training", ch, 2)
    assert t0["hp"] < t1["hp"] < t2["hp"], (ch, t0, t1, t2)
    if last_n is not None:
        assert t0["hp"] > last_n, (ch, t0, last_n)
    last_n = t0["hp"]
print("T8 OK：训练难度表 普通<困难<extra；普通 HP 1→8 章 35k→130k")

print("ALL OK（wa252）")
