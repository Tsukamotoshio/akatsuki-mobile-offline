# -*- coding: utf-8 -*-
"""从 webroot/design 直读 progressive_price 表（MonoBehaviour._rows，同 build_design_json）
并写出 servers/progressive_price.json 供服务器读取。"""
import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import UnityPy

DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "progressive_price.json")

found = None
for p in sorted(glob.glob(os.path.join(DESIGN, "design_*.unity3d"))):
    try:
        env = UnityPy.load(p)
    except Exception:
        continue
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        nm = (d.get("m_Name") or "").lower()
        rows = d.get("_rows")
        if nm == "progressive_price" and rows is not None:
            found = rows
            print("抓到 progressive_price: %d 行 (from %s)" % (len(rows), os.path.basename(p)))
            break
    if found is not None:
        break

if found is None:
    print("未找到")
    raise SystemExit(1)
out = {str(r["_id"]): {k: v for k, v in r.items() if v not in (0, None, [], "")}
       for r in found}
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
print("写出", OUT)
