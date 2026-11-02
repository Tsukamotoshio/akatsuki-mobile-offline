# -*- coding: utf-8 -*-
"""无限之塔 200 层敌人编成还原（2026-10-21，用户第 16 条）。

数据源：akatuki.swiki.jp「無限の塔」报酬表（tower_floor_lineups.json），
build_tower_mobs.py -> tower_mobs.json。

T1 200 层全部映射到 mob_group 23571-23770
T2 第 1 层：800001×2 + 800002×4（原版精确套装）
T3 第 5 层：800017/800019/800018（ダン/ガルシア/アイネス）
T4 第 70 层：6 人，role 全部命中 800301-800322 套装
T5 第 100 层：4 人，HP=16000（推奨戦力 80000 的曲线）
T6 195/200 层：random_pool + random_count=[4,6]
T7 trigger_mob_spec：23571 -> 6 人；23670 -> 4 人；23765 -> 4-6 人
T8 roster 里的 role 全部存在于 role_battle_info
"""
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B              # noqa: E402
import endless_tower as ET      # noqa: E402

with open(os.path.join(HERE, "tower_mobs.json"), encoding="utf-8") as f:
    DATA = json.load(f)
with open(os.path.join(HERE, "endless_tower.json"), encoding="utf-8") as f:
    FLOORS = json.load(f)["floors"]
with open(os.path.join(HERE, "role_battle_info.json"), encoding="utf-8") as f:
    RBI = json.load(f)

# ---- T1 200 层映射 --------------------------------------------------------
assert len(DATA) == 200, len(DATA)
for i in range(1, 201):
    mg = str(FLOORS[str(i)]["mob_group"])
    assert mg in DATA, ("第%d层缺 %s" % (i, mg))
    assert DATA[mg]["source_floor"] == i, (i, DATA[mg].get("source_floor"))
print("T1 OK：200 层全部映射（23571-23770）")

# ---- T2 第 1 层精确 ------------------------------------------------------
r1 = DATA["23571"]["roster"]
assert len(r1) == 6, r1
assert [e["role"] for e in r1] == [800001, 800001, 800002, 800002,
                                   800002, 800002], r1
assert r1[0]["hp"] == 2500.0 and r1[0]["spd"] == 20.0, r1[0]
print("T2 OK：第1层 800001×2 + 800002×4（HP2500/SPD20）")

# ---- T3 第 5 层角色 ------------------------------------------------------
r5 = DATA["23575"]["roster"]
assert [e["role"] for e in r5] == [800017, 800019, 800018], r5
assert [e["name"] for e in r5] == ["ダン", "ガルシア", "アイネス"], r5
print("T3 OK：第5层 ダン/ガルシア/アイネス（800017/800019/800018）")

# ---- T4 第 70 层 exact 套装 ----------------------------------------------
r70 = DATA["23640"]["roster"]
assert len(r70) == 6, r70
assert all(800301 <= e["role"] <= 800322 for e in r70), r70
assert [e["name"] for e in r70] == ["リース", "エンネア", "みっしぃ",
                                    "クルツ", "オリビエ", "リーシャ"], r70
print("T4 OK：第70层 6 人全部命中 800301-800322 原版套装")

# ---- T5 第 100 层 approx ------------------------------------------------
r100 = DATA["23670"]["roster"]
assert len(r100) == 4, r100
assert [e["name"] for e in r100] == ["ナハト", "ロナード", "クロエ", "リーヴ"], r100
assert all(e["hp"] == 16000.0 for e in r100), r100
print("T5 OK：第100层 4 人 / HP16000（推奨戦力 80000 曲线）")

# ---- T6 195/200 random ---------------------------------------------------
for f, mg in ((195, "23765"), (200, "23770")):
    tab = DATA[mg]
    assert tab.get("random_pool"), (f, tab.keys())
    assert tab.get("random_count") == [4, 6], tab.get("random_count")
    assert len(tab["random_pool"]) >= 50, len(tab["random_pool"])
    assert tab["source"] == "swiki-random", tab
print("T6 OK：195/200 层 random_pool（%d 角色，抽 4-6 人）"
      % len(DATA["23765"]["random_pool"]))

# ---- T7 trigger_mob_spec -------------------------------------------------
s1 = B.trigger_mob_spec(None, 23571, 208, 200001)
assert s1 and len(s1["roles"]) == 6, s1
assert s1["hps"][0] == 2500.0 and s1["atk_list"][0] == 9306, s1
s100 = B.trigger_mob_spec(None, 23670, 220, 200100)
assert s100 and len(s100["roles"]) == 4, s100
random.seed(12345)
for _ in range(30):
    s195 = B.trigger_mob_spec(None, 23765, 220, 200195)
    assert s195 and 4 <= len(s195["roles"]) <= 6, s195
    pool_roles = {e["role"] for e in DATA["23765"]["random_pool"]}
    assert set(s195["roles"]) <= pool_roles, s195
print("T7 OK：trigger_mob_spec 23571->6人 / 23670->4人 / 23765->4-6人")

# ---- T8 role 有效性 ------------------------------------------------------
bad = []
for mg, tab in DATA.items():
    for e in tab.get("roster") or []:
        if str(e["role"]) not in RBI:
            bad.append((mg, e["role"]))
    for e in tab.get("random_pool") or []:
        if str(e["role"]) not in RBI:
            bad.append((mg, e["role"]))
assert not bad, bad[:20]
print("T8 OK：roster/random_pool 的 role 全部在 role_battle_info")

print("ALL OK")
