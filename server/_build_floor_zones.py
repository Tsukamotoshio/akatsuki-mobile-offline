# -*- coding: utf-8 -*-
"""扫描 floor 文件的区域签名（ModuleList 的 art/dungeon 模块名前缀）。
产物：_incoming/floor_zone_scan.json { "fam_var": {"zone": "wind", "mods": n, ...} }

背景（2026-10-13 晚⑦）：七曜回廊(2001-2028)在 floor_generating 里**没有行**，
_build_event_sections 的 {P}{sec} 兜底撞进了 320xx（宝物庫）家族——
巨石回廊/溶岩等区的图实际是"宝物庫的图"（用户实机"巨石回廊连接到了米拉副本"）。
要靠内容判定每个家族属于哪个区域，重建正确映射。
"""
import glob
import io
import json
import os
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_incoming", "floor_zone_scan.json")

ZONE_PREFIXES = ("eart", "wate", "fire", "wind", "time", "spac", "mira",
                 "test", "tuto", "hall", "town", "dung")

files = sorted(glob.glob(os.path.join(ROOT, "webroot", "data",
                                      "data_dungeon_floor_json_*.unity3d")))
print("floor 文件总数:", len(files))

# 只扫需要的范围（全扫太慢）：2xxxx(七曜候选) + 3xxxx + 5xxxx
sel = []
for p in files:
    m = re.search(r"floor_json_(\d+)_(\d+)\.unity3d$", os.path.basename(p))
    if not m:
        continue
    fam = int(m.group(1))
    if 20000 <= fam < 22000 or 30000 <= fam < 40000 or 52000 <= fam < 53000:
        sel.append(p)
print("选中扫描:", len(sel))

out = {}
if os.path.exists(OUT):
    try:
        out = json.load(open(OUT, encoding="utf-8"))
    except ValueError:
        out = {}

for i, p in enumerate(sel):
    m = re.search(r"floor_json_(\d+)_(\d+)\.unity3d$", os.path.basename(p))
    key = "%s_%s" % (m.group(1), m.group(2))
    if key in out:
        continue
    try:
        env = UnityPy.load(p)
    except Exception as e:
        out[key] = {"zone": "ERR", "err": str(e)[:80]}
        continue
    mods = None
    for o in env.objects:
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if isinstance(d.get("ModuleList"), dict):
            mods = d["ModuleList"]
            break
    if mods is None:
        # TextAsset 形态
        for o in env.objects:
            try:
                if o.type.name == "TextAsset":
                    d = o.read()
                    txt = d.m_Script
                    if isinstance(txt, bytes):
                        txt = txt.decode("utf-8", "replace")
                    j = json.loads(txt)
                    mods = j.get("ModuleList")
                    break
            except Exception:
                pass
    counts = {}
    zone = "?"
    if isinstance(mods, dict):
        for chan, arr in mods.items():
            if chan != "art/dungeon/source":
                continue
            for it in (arr or []):
                nm = str(it.get("ModuleName") or "")
                pre = nm[:4].lower()
                if re.match(r"[a-z]", pre):
                    counts[pre] = counts.get(pre, 0) + 1
    if counts:
        zone = max(counts, key=counts.get)
    out[key] = {"zone": zone, "prefixes": counts}
    if (i + 1) % 40 == 0:
        print("... %d/%d" % (i + 1, len(sel)))

json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
print("写入", OUT, len(out), "条")

# 汇总：按家族打印 zone
fams = {}
for key, v in out.items():
    fam = key.split("_")[0]
    fams.setdefault(fam, []).append((key.split("_")[1], v.get("zone")))
print()
for fam in sorted(fams, key=int):
    zs = sorted(set(z for _, z in fams[fam]))
    print("  fam %-6s vars=%-22s zone=%s" % (fam, [v for v, _ in fams[fam]][:10], zs))
