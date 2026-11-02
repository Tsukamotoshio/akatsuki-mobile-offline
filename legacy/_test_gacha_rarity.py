# -*- coding: utf-8 -*-
"""wa231：卡池 ★ 桶必须用同稀有度 role 版本（G1-G5）。"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "gacha_cfg"))
import gacha_tool as G  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-46s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


with io.open(os.path.join(HERE, "role_names.json"), encoding="utf-8") as f:
    rn = json.load(f)["roles"]
obj = G.GachaTab.__new__(G.GachaTab)
obj.role_names = rn

# G1 魔弓 3★ -> 4★
new, sw = obj.resolve_role_rarity(7103, 4)
chk("G1 魔弓 7103->7104", new == 7104 and sw, "%s %s" % (new, sw))
# G2 莉丝 3★ -> 4★
new, sw = obj.resolve_role_rarity(1303, 4)
chk("G2 莉丝 1303->1304", new == 1304 and sw, "%s %s" % (new, sw))
# G3 同装扮（制服莉夏）5★ -> 6★，保留 avatar
new, sw = obj.resolve_role_rarity(62105, 6)
chk("G3 制服莉夏 62105->62106", new == 62106 and sw, "%s %s" % (new, sw))
# G4 已是目标星级：不动
new, sw = obj.resolve_role_rarity(2504, 4)
chk("G4 2504 stays", new == 2504 and not sw, "%s %s" % (new, sw))
# G5 数据：组 10008 的 4★ 桶全部是真实 4★
with io.open(os.path.join(HERE, "gacha_boxes.json"), encoding="utf-8") as f:
    pool = json.load(f)["groups"]["10008"]["4"]
bad = []
for rid, _w in pool:
    rec = rn.get(str(rid)) or {}
    if int(rec.get("rarity") or 0) != 4:
        bad.append((rid, rec.get("rarity")))
chk("G5 group10008 4star", not bad, bad)

print()
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK")
