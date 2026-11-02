# -*- coding: utf-8 -*-
"""trigger 战（训练/塔）数值覆盖自测 —— 用假 mob_overrides 模块，不写文件。"""
import io
import sys
import types

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

OV = {
    ("trig:23571", "tmob-23571-1"): {
        "role": 800002, "hp": 4321, "spd": 33.5, "atk": 9301, "lv": 7,
        "def": 111, "adf": 222, "positions": [[5, 6, 6]],
    },
}
ST = {("trig:23571", None): [{"id": 12312, "params": [2]}]}
PS = {("trig:23571", None): [11171]}
POS = {("trig:23571", "tmob-23571-2"): [[2, 3, 1]]}

fake = types.ModuleType("mob_overrides")


def get(floor, uid):
    return OV.get((floor, uid)) or {}


def enemy_statuses(floor, uid=None):
    return ST.get((floor, uid)) or []


def enemy_passives(floor, uid=None):
    return PS.get((floor, uid)) or []


def enemy_positions(floor, uid):
    ov = OV.get((floor, uid)) or {}
    if ov.get("positions"):
        return ov["positions"]
    return POS.get((floor, uid)) or []


fake.get = get
fake.enemy_statuses = enemy_statuses
fake.enemy_passives = enemy_passives
fake.enemy_positions = enemy_positions
sys.modules["mob_overrides"] = fake

import battle  # noqa: E402

# T1 无覆盖（换一个 mob_group）→ 原样（没有 4321/33.5 这类覆盖值）
sp0 = battle.trigger_mob_spec(None, 23572, 208)
assert sp0["roles"], sp0["roles"]
assert 4321.0 not in sp0["hps"] and 33.5 not in sp0["spds"], sp0
print("T1 OK：无覆盖的塔层原样")

# T2 有覆盖 → 数值/角色/等级/状态/被动/站位
sp = battle.trigger_mob_spec(None, 23571, 208)
assert sp["roles"][0] == 800002, sp["roles"]
assert sp["hps"][0] == 4321.0, sp["hps"]
assert sp["spds"][0] == 33.5, sp["spds"]
assert sp["atk_list"][0] == 9301, sp["atk_list"]
assert sp["lv"] == 7, sp["lv"]
assert sp["enemy_statuses"][0]["id"] == 12312, sp["enemy_statuses"]
assert sp["enemy_passives"] == [11171], sp["enemy_passives"]
assert sp["defs"][0] == 111.0 and sp["adfs"][0] == 222.0, sp
assert len(sp["positions"]) == len(sp["roles"]), sp["positions"]
assert sp["positions"][0][:2] == [5, 6], sp["positions"]
assert sp["positions"][1][:2] == [2, 3], sp["positions"]
print("T2 OK：role/hp/spd/atk/lv/状态/被动/站位全部生效")

# T3 单怪分支（trigger_mobs role/count）也能覆盖
old = battle._load_trigger_mobs
try:
    battle._TRIGGER_MOBS = {"999999": {"role": 107003, "hp": 10.0,
                                       "spd": 15.0, "atk": 9003, "count": 2}}
    OV[("trig:999999", "tmob-999999-2")] = {"hp": 123.0, "spd": 44.0}
    sp3 = battle.trigger_mob_spec(None, 999999, 205)
    assert sp3["hps"][1] == 123.0 and sp3["spds"][1] == 44.0, sp3
    assert sp3["hps"][0] == 10.0, sp3
    print("T3 OK：单一怪种分支按 uid 单独覆盖")
finally:
    battle._TRIGGER_MOBS = old

print("ALL OK — trigger 战数值覆盖")
