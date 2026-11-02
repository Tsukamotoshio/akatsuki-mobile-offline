# -*- coding: utf-8 -*-
"""战斗设置工具（mob_overrides.json）自测（2026-10-20）。

用户需求①："单独做一个战斗设置工具……可以单独去替换某个怪物以及
更改 HP/防御等基础属性，以便设置整个战斗数值。"

覆盖：
  M1  mob_overrides 热载入（mtime 改变后重新读取）；
  M2  _apply_mob_override：role 替换 + hp/spd/atk 用新 role 默认值；
  M3  显式 hp/spd/def/adf/lv/atk 覆盖；
  M4  dungeon.mob_spec_for 第一层 ×6 时 defs/adfs 同步复制；
  M5  BOSS 层（idx>0）不复制；
  M6  battle.player_damage 优先用 spec["defs"]（写死 DEF=999999 → 伤害 1）。
"""
import io
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import dungeon as DU
import mob_overrides as MO

# ---------------------------------------------------------------- M1 热载入
tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "_tmp_mo_test.json")
old_path = MO._PATH
MO._PATH = tmp
try:
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump({"floors": {"X": {"1": {"hp": 10}}}}, f)
    MO._cache["mtime"] = None
    assert MO.get("X", "1").get("hp") == 10
    time.sleep(0.02)
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump({"floors": {"X": {"1": {"hp": 20}}}}, f
                  )
    os.utime(tmp, None)
    assert MO.get("X", "1").get("hp") == 20, MO.get("X", "1")
finally:
    MO._PATH = old_path
    try:
        os.remove(tmp)
    except OSError:
        pass
print("M1 OK：mob_overrides 按 mtime 热载入")

# ---------------------------------------------------------------- M2 替换
spec = {"roles": [100128], "hps": [700.0], "spds": [16.0], "atk": 9301,
        "lv": 1}
rb = B.role_battle_info().get("100227") or {}
out = DU._apply_mob_override(dict(spec), {"role": 100227})
assert out["roles"] == [100227]
assert abs(out["hps"][0] - float(rb["hp"])) < 0.01, (out["hps"], rb["hp"])
assert abs(out["spds"][0] - float(rb["spd"])) < 0.01
assert out["atk"] == int(rb["atk"])
print("M2 OK：替换 role 时 hp/spd/atk 用新角色默认值")

# ---------------------------------------------------------------- M3 显式值
ov = {"role": 100227, "hp": 9999, "spd": 21.5, "def": 111,
      "adf": 222, "lv": 7, "atk": 9002}
out = DU._apply_mob_override(dict(spec), ov)
assert out["hps"] == [9999.0] and out["spds"] == [21.5]
assert out["defs"] == [111.0] and out["adfs"] == [222.0]
assert out["lv"] == 7 and out["atk"] == 9002
print("M3 OK：显式 hp/spd/def/adf/lv/atk 覆盖")

# ---------------------------------------------------------------- M4 ×6
FLOOR = "50001_00001"
mobs = DU.FLOOR_MOBS.get(FLOOR) or {}
assert mobs, "缺少测试楼层 %s" % FLOOR
uid = sorted(mobs)[0]
info = mobs[uid]
assert int(info.get("cls") or 0) < 2, info


class FakeConn:
    def __init__(self, names, idx, sec=5001):
        self.state = {
            "dungeon_section": sec,
            "dungeon_floor_idx": idx,
            "dungeon_floor_names": names,
        }
        self.pushes = []

    def push(self, *a, **kw):
        self.pushes.append((a, kw))


pool = None
for row in (DU._explore_runs().get(str(5001)) or {}).get("pools") or []:
    if FLOOR in row:
        pool = list(row)
        break
assert pool, "50001_00001 不在 5001 的池里"
c = FakeConn([FLOOR], 0)
orig_get = MO.get
MO.get = lambda floor, u: ({"hp": 12345, "def": 321, "adf": 654, "atk": 9302}
                           if (str(floor) == FLOOR and str(u) == uid)
                           else {})
try:
    spec = DU.mob_spec_for(c, uid)
finally:
    MO.get = orig_get
assert len(spec["roles"]) == 6 and spec["hps"] == [12345.0] * 6
assert spec["defs"] == [321.0] * 6 and spec["adfs"] == [654.0] * 6
assert spec["atk"] == 9302
print("M4 OK：第一层 ×6 时 defs/adfs 同步复制")

# ---------------------------------------------------------------- M5 BOSS
boss = (DU._explore_runs().get("5001") or {}).get("boss")
assert DU.FLOOR_MOBS.get(boss), "缺少 BOSS 层 %s" % boss
c2 = FakeConn([pool], 1)
MO.get = lambda floor, u: {}
try:
    spec2 = DU.mob_spec_for(c2, sorted(DU.FLOOR_MOBS[boss])[0])
finally:
    MO.get = orig_get
assert len(spec2["roles"]) == 1
print("M5 OK：BOSS 层不复制 ×6")

# ---------------------------------------------------------------- M6 伤害
phys_id = None
magic_id = None
for k, v in B._battle_meta().items():
    try:
        if float(v[0]) < 100:
            continue
        if len(v) > 1 and v[1]:
            magic_id = magic_id or int(k)
        else:
            phys_id = phys_id or int(k)
    except (TypeError, ValueError, IndexError):
        continue
assert phys_id is not None and magic_id is not None
fake_spec = {"roles": [100128], "hps": [700.0], "spds": [16.0],
             "lv": 1, "atk": 9301}
orig_mobs = B._battle_mobs
orig_ps = B.player_starter_roles
orig_br = B.bench_roles
B._battle_mobs = lambda conn: fake_spec
B.player_starter_roles = lambda conn=None: [62112]
B.bench_roles = lambda conn=None: []
try:
    caster_order = 0
    tgt_order = 1          # enemy_first_order = 1
    p1, _, _ = B.player_damage(c, caster_order, phys_id, tgt_order)
    fake_spec["defs"] = [999999.0]
    p2, _, _ = B.player_damage(c, caster_order, phys_id, tgt_order)
    m1, _, _ = B.player_damage(c, caster_order, magic_id, tgt_order)
    fake_spec["adfs"] = [999999.0]
    m2, _, _ = B.player_damage(c, caster_order, magic_id, tgt_order)
finally:
    B._battle_mobs = orig_mobs
    B.player_starter_roles = orig_ps
    B.bench_roles = orig_br
assert p2 == 1 and m2 == 1, (p2, m2)
assert p1 > p2 and m1 > m2, (p1, p2, m1, m2)
print("M6 OK：player_damage 优先用 defs/adfs（物理 %d→%d，魔法 %d→%d）"
      % (p1, p2, m1, m2))

print("全部 PASS")
