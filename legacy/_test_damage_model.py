# -*- coding: utf-8 -*-
"""数值计算器模型回归（wa230）：D1-D7。"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "studio"))
import damage_model as M  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-46s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


# D1 角色名/技能表
chk("D1 name", M.role_name(62112) != "role 62112", M.role_name(62112))
sk = M.role_skills(62112)
chk("D2 skills", len(sk) >= 4, "%d skills" % len(sk))
names = [s["name"] for s in sk]
chk("D2b 龍爪斬 max", any("龍爪斬" in n for n in names),
    [n for n in names if "龍爪斬" in n][:2])
chk("D2b2 max level", any("Ⅳ" in n or "Ⅲ" in n for n in names),
    names[:2])
sk206 = M.role_skills(206)
sk306 = M.role_skills(306)
chk("D2c group fallback", len(sk206) > 0 and len(sk306) > 0,
    "206=%d 306=%d" % (len(sk206), len(sk306)))
sk8401 = M.role_skills(8401)
chk("D2d craft_learning fallback", len(sk8401) > 0,
    "8401=%d %s" % (len(sk8401), [s["name"] for s in sk8401[:2]]))

# D3 公式：威力/弱点/暴击
st = M.mob_stats(100201, 50)
tgt = {"hp": 100000, "def": 500, "adf": 500, "receive_pct": 0,
       "elem": {}, "elem_taken": {}}
base = {"level": 80, "hp": 10000, "str": 2000, "ats": 2000, "def": 500,
        "adf": 500, "spd": 90, "crit": 0.0, "crit_extra": 0.0,
        "dmg_pct": 0.0, "atk_pct": 0.0, "receive_pct": 0.0,
        "elem_bonus": {}}
s100 = {"id": 0, "name": "t", "power": 100, "magic": False,
        "element": 0, "delay": 30}
s200 = dict(s100, power=200)
d100 = M.calc_damage(base, s100, tgt)
d200 = M.calc_damage(base, s200, tgt)
chk("D3 power", d200 > d100, "%d -> %d" % (d100, d200))
tgt_w = dict(tgt, elem={3: 1})
d_w = M.calc_damage(base, dict(s100, element=3), tgt_w)
chk("D3b weakness", d_w > d100, "%d vs %d" % (d_w, d100))
d_c = M.calc_damage(base, s100, tgt, crit=True)
chk("D3c crit", d_c > d100, "%d vs %d" % (d_c, d100))
d_r = M.calc_damage(base, s100, dict(tgt, receive_pct=50))
chk("D3d reduce", d_r < d100, "%d vs %d (50%%)" % (d_r, d100))
d_heal = M.calc_damage(base, dict(s100, power=0), tgt)
chk("D3e support=0", d_heal == 0, "%d" % d_heal)

# D4 敌方属性
chk("D4 mob hp", st["hp"] > 0 and st["def"] > 0,
    "100201 Lv50 HP %d DEF %d" % (st["hp"], st["def"]))
wb = M.mob_stats(990305, 80)
chk("D4b boss", wb["hp"] >= 1_000_000,
    "990305 Lv80 HP %d" % wb["hp"])

# D5 敌方技能表
wb_sk = M.enemy_skill_list(990305)
chk("D5 boss skills", len(wb_sk) >= 2,
    ["%s:%s" % (s["kind"], s["id"]) for s in wb_sk])
mob_sk = M.enemy_skill_list(100201)
chk("D5b mob skills", any(s["id"] == 3001 for s in mob_sk),
    ["%s:%s" % (s["kind"], s["id"]) for s in mob_sk])

# D6 期望值
base0 = dict(base, crit=0.0)
r0 = M.damage_row(base0, s100, tgt, spd=90)
chk("D6 exp=normal", r0["expected"] == r0["normal"],
    "%d/%d" % (r0["expected"], r0["normal"]))
base50 = dict(base, crit=50.0)
r50 = M.damage_row(base50, s100, tgt, spd=90)
chk("D6b exp range", r50["normal"] < r50["expected"] < r50["crit"],
    "%d < %d < %d" % (r50["normal"], r50["expected"], r50["crit"]))
chk("D6c per100", r0["per100"] > 0 and r0["delay"] > 0,
    "delay %d per100 %.1f" % (r0["delay"], r0["per100"]))

# D7 方案保存/载入
members = [{"role": 62112, "name": M.role_name(62112), "level": 80,
            "hp": 10000, "str": 2000, "ats": 2000, "def": 500,
            "adf": 500, "spd": 90, "crit": 5, "crit_extra": 50,
            "dmg_pct": 0, "atk_pct": 0, "receive_pct": 0,
            "elem_bonus": {}, "skills": sk}]
tgt2 = dict(tgt, elem={3: 1, 2: -1})
path = os.path.join(tempfile.gettempdir(), "_wa230_plan_test.json")
M.save_scenario(path, members, tgt2, {"name": "boss"})
d = M.load_scenario(path)
os.unlink(path)
chk("D7 roundtrip", d["members"][0]["role"] == 62112
    and d["target"]["elem"]["3"] == 1, d["members"][0]["name"])

print()
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK")
