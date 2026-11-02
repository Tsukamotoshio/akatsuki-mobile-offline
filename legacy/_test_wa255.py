# -*- coding: utf-8 -*-
"""wa255：2026-10-25 第二批（训练/大乱斗/塔战技 AI、体型 1 只、装备 0.7）。

T1 训练（71001）仍 6 只，enemy_craft_rate=1.0
T2 大体型训练关（73006，role 100349=3x3）只放 1 只
T3 大乱斗（80111）保持 2 人，enemy_craft_rate=1.0
T4 无限之塔（200007/mob 23577）enemy_craft_rate=1.0
T5 普通剧情战（60001）不带 enemy_craft_rate
T6 装备类型不契合：同件装备 → STR/ATS/DEF/ADF 的装备加成 ×0.7
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B           # noqa: E402
import design as D           # noqa: E402
import role_attrs as RA      # noqa: E402
import training_tuning as TT  # noqa: E402


class FakeConn:
    def __init__(self):
        self.state = {}
        self.pushes = []
        self.addr = "wa255"

    def push(self, *a, **kw):
        self.pushes.append((a, kw))


def spec_of(trigger):
    conn = FakeConn()
    row = D.trigger(int(trigger)) or {}
    mg = int(row.get("_aBattleMobGroup") or 0)
    scene = int(row.get("_aBattleScene") or 0)
    return B.trigger_mob_spec(conn, mg, scene, int(trigger)), mg


# ---- T1 训练 6 只 + 战技 AI 1.0 ----
sp, mg = spec_of(71001)
assert sp.get("tuned") == "training", sp.get("tuned")
assert len(sp["roles"]) == 6 and len(sp.get("enemy_roles") or []) == 6
assert sp.get("enemy_craft_rate") == 1.0, sp.get("enemy_craft_rate")
print("T1 OK：训练 71001 6 只 / craft_rate=1.0")

# ---- T2 大体型训练关只放 1 只 ----
sp, mg = spec_of(73006)
assert sp.get("tuned") == "training", sp.get("tuned")
assert len(sp["roles"]) == 1, sp["roles"]
assert TT._role_size(sp["roles"][0]) == 1, sp["roles"]
assert len(sp.get("enemy_roles") or []) == 1
assert len(sp.get("uids") or []) == 1
assert sp.get("enemy_craft_rate") == 1.0
assert sp["enemy_roles"][0]["id"] == sp["roles"][0]
print("T2 OK：训练 73006 大体型 role %s → 1 只" % sp["roles"][0])

# 对照：同章节普通体型训练关仍 6 只
sp2, _ = spec_of(73001)
assert len(sp2["roles"]) == 6, sp2["roles"]
print("T2b OK：训练 73001（普通体型）仍 6 只")

# ---- T3 大乱斗 ----
sp, mg = spec_of(80111)
assert sp.get("tuned") == "royale"
assert len(sp["roles"]) == 2
assert sp.get("enemy_craft_rate") == 1.0
print("T3 OK：大乱斗 80111 2 人 / craft_rate=1.0")

# ---- T4 无限之塔 ----
conn = FakeConn()
sp = B.trigger_mob_spec(conn, 23577, 208, 200007)
assert sp and sp.get("roles"), sp
assert sp.get("enemy_craft_rate") == 1.0, sp.get("enemy_craft_rate")
assert sp.get("tuned") is None
print("T4 OK：无限之塔 第7层 %d 只 / craft_rate=1.0" % len(sp["roles"]))

# ---- T5 剧情战不受影响 ----
sp, _ = spec_of(60001)
assert sp.get("tuned") is None
assert "enemy_craft_rate" not in sp, sp.get("enemy_craft_rate")
print("T5 OK：剧情战 60001 无 craft_rate 覆盖")

# ---- T6 装备不契合 ×0.7（STR6/ATS8/DEF7/ADF9） ----
T = RA._tables()
row = T["roles"]["62112"]
mw0, ma0 = int(row[6]), int(row[7])
assert mw0 == 1 and ma0 == 11, (mw0, ma0)

base_rd = {
    "uid": "role-local-62112", "level": 80,
    "equipment": [0, 0, 0], "equipment_lv": [0, 0, 0],
    "orbment": [0] * 7, "quartz": [0] * 7, "quartz_lv": [0] * 7,
    "avatar": {}, "attr_bonus": {},
}
conn = FakeConn()
none = RA.player_attrs(conn, 62112, "role-local-62112", rd=base_rd,
                       apply_test=False)

STATS = (6, 7, 8, 9)
try:
    # weapon 410000：equipment subType=1 == masterWeapon
    rd = dict(base_rd)
    rd["equipment_item"] = {"1": {"iid": 410000, "attr": {}}}
    row[6] = 1
    full = RA.player_attrs(conn, 62112, "role-local-62112", rd=rd,
                           apply_test=False)
    row[6] = 2                      # 换成不契合
    pen = RA.player_attrs(conn, 62112, "role-local-62112", rd=rd,
                          apply_test=False)
    deltas = []
    for k in STATS:
        df = full[k] - none[k]
        dp = pen[k] - none[k]
        if df <= 0:
            continue
        deltas.append((k, df, dp))
        ratio = dp / float(df)
        assert 0.66 <= ratio <= 0.74, (k, df, dp, ratio)
    assert deltas, "武器 410000 没有 STR/ATS/DEF/ADF 加成"
    print("T6 OK：武器不契合 ×0.7 %s" % deltas)

    # armor 500000：equipment subType=11 == masterArmor
    row[6] = mw0
    rd = dict(base_rd)
    rd["equipment_item"] = {"2": {"iid": 500000, "attr": {}}}
    row[7] = 11
    full = RA.player_attrs(conn, 62112, "role-local-62112", rd=rd,
                           apply_test=False)
    row[7] = 12
    pen = RA.player_attrs(conn, 62112, "role-local-62112", rd=rd,
                          apply_test=False)
    deltas = []
    for k in STATS:
        df = full[k] - none[k]
        dp = pen[k] - none[k]
        if df <= 0:
            continue
        deltas.append((k, df, dp))
        ratio = dp / float(df)
        assert 0.66 <= ratio <= 0.74, (k, df, dp, ratio)
    assert deltas, "防具 500000 没有 STR/ATS/DEF/ADF 加成"
    print("T6b OK：防具不契合 ×0.7 %s" % deltas)
finally:
    row[6] = mw0
    row[7] = ma0

print("ALL OK（wa255）")
