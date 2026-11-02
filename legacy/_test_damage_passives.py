# -*- coding: utf-8 -*-
"""wa232：数值计算器 6★ 一般召集 + 全队 Passive/Command（P1-P8）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "studio"))
import damage_model as M  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-46s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


ids = M.normal_shop_role_ids()
chk("P1 shop 6star", len(ids) == 295
    and all(int(M.role_rec(r).get("rarity") or 0) == 6 for r in ids),
    "%d roles" % len(ids))
labels = M.role_picker_labels(shop_only=True)
chk("P1b labels", len(labels) == 295 and all(x.endswith("★6") for x in labels),
    labels[:2])

sk = M.role_skills(62106)
chk("P2 max skills", len(sk) == 4
    and any("Ⅳ" in s["name"] or "Ⅲ" in s["name"] for s in sk),
    [s["name"] for s in sk])

ps = M.role_passives(62106)
moon = [p for p in ps if "月光の凶刃" in (p["name"] or "")]
smiles = [p for p in ps if p.get("smile")]
chk("P3 command", bool(moon) and moon[0]["scope"] == "party"
    and moon[0]["effects"]["attr_pct"].get(6) == 25
    and len(moon[0]["effects"]["dmg_rows"]) == 1,
    moon[0]["name"] if moon else "missing")
chk("P3b smile", len(smiles) == 1 and smiles[0].get("smile") == 500
    and smiles[0]["scope"] == "party",
    [(p["name"], p.get("smile")) for p in smiles])

members = [M.new_member(r, 40) for r in (62106, 1306, 7106, 2506)]
tgt = {"hp": 1000000, "def": 500, "adf": 500, "receive_pct": 0,
       "elem": {}, "elem_taken": {}}
eff, et, details = M.party_passive_context(members, tgt, True)
chk("P4 party str", all(abs(e["str"] - m["str"] * 1.67) < 2
                        for m, e in zip(members, eff)),
    [round(e["str"]) for e in eff])
chk("P4b party adf", all(abs(e["adf"] - m["adf"] * 1.40) < 2
                         for m, e in zip(members, eff)),
    [round(e["adf"]) for e in eff])
chk("P4c party smile", all(abs(e["dmg_pct"] - 500) < 1 for e in eff),
    [e["dmg_pct"] for e in eff])

# 混合作用域：サンシャインクラッド 是敌方 debuff，不能算到自己人头上
m2 = [M.new_member(60906, 40)]
e2, t2, d2 = M.party_passive_context(m2, tgt, True)
chk("P5 enemy debuff", t2["def"] == 450 and t2["adf"] == 450
    and t2["receive_pct"] == -25,
    "DEF %s ADF %s rcv %s" % (t2["def"], t2["adf"], t2["receive_pct"]))
chk("P5b self buff", e2[0]["receive_pct"] == 100 and e2[0]["crit"] == 30,
    "rcv %s crit %s" % (e2[0]["receive_pct"], e2[0]["crit"]))

chk("P6 scope text", M._text_scope(133293) == "party"
    and M._text_scope(124093) == "self",
    (M._text_scope(133293), M._text_scope(124093)))

m80 = M.new_member(62106)
m40 = M.new_member(62106, 40)
chk("P9 default Lv80", m80["level"] == 80 and m80["hp"] > m40["hp"],
    "Lv%s HP %s (Lv40 %s)" % (m80["level"], m80["hp"], m40["hp"]))

sk2 = M.role_skills(60906)[0]
d0 = M.damage_row(m2[0], sk2, tgt)
d1 = M.damage_row(e2[0], sk2, t2)
chk("P7 damage up", d1["expected"] > d0["expected"],
    "%d -> %d" % (d0["expected"], d1["expected"]))

enemy = {"str": 5000, "ats": 5000, "def": 0, "adf": 0, "spd": 30,
         "crit": 0, "crit_extra": 0, "dmg_pct": 0, "atk_pct": 0}
esk = {"name": "t", "power": 100, "magic": False, "element": 0}
raw = M.calc_damage(enemy, esk, m2[0])
mit = M.calc_damage(enemy, esk, e2[0])
chk("P8 enemy mitigated", mit < raw, "%d -> %d" % (raw, mit))

print()
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK")
