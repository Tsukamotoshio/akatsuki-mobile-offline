# -*- coding: utf-8 -*-
"""把星盘/星石设计表抽进 design_data.json（③⁸¹）。

导出：
    star_stone —— 644 行（slot_element_type / element1..7 / insert_group /
                  level_group / upgrade_price / exp_group）
    star_plate —— 10413 行（role_group / slot_skill_group / slot_element /
                  active_slot / open_slot_cost_id / skill_group / level ...）
    item_exp   —— 142 行（exp_group / lv / exp，星石强化经验表）

用法：uv run --offline --with UnityPy==1.25.4 python build_star_data.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(BASE, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "design_data.json")

WANT = ("star_stone", "star_plate", "item_exp", "cost")

# 只要星石强化可能用到的 cost 行（star_stone._upgradePrice 引用的）
STAR_COST_IDS = None

# star_plate 字段裁剪（元素/天赋线/开放消耗/技能名等）
PLATE_FIELDS = [
    "_id", "_roleGroup", "_slotSkillGroup", "_slotElement", "_activeSlot",
    "_activeSlotNoLine", "_openSlotCostId", "_slotName", "_skillGroup",
    "_level", "_skillname", "_skillNote",
    "_element1Need", "_element2Need", "_element3Need", "_element4Need",
    "_element5Need", "_element6Need", "_element7Need",
]


def nonzero(row):
    out = {}
    for k, v in row.items():
        if v in (0, None, "", False):
            continue
        if isinstance(v, list) and not any(v):
            continue
        out[k] = v
    return out


def main():
    found = {}
    cost_rows = None
    for r, _, fs in os.walk(DESIGN):
        for f in sorted(fs):
            p = os.path.join(r, f)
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
                if nm not in WANT or rows is None:
                    continue
                if nm == "cost":
                    if cost_rows is None:
                        cost_rows = rows
                        print("抓到 cost: %d 行 (from %s)" % (len(rows), f))
                    continue
                if nm in found:
                    continue
                if nm == "star_plate":
                    found[nm] = {
                        str(row["_id"]): nonzero({k: row.get(k)
                                                  for k in PLATE_FIELDS})
                        for row in rows}
                else:
                    found[nm] = {str(row["_id"]): nonzero(row)
                                 for row in rows}
                print("抓到 %s: %d 行 (from %s)" % (nm, len(rows), f))

    # cost 只留星石强化 / 星盘开槽引用的行
    if cost_rows is not None:
        need = set()
        for row in (found.get("star_stone") or {}).values():
            if row.get("_upgradePrice"):
                need.add(int(row["_upgradePrice"]))
        for row in (found.get("star_plate") or {}).values():
            if row.get("_openSlotCostId"):
                need.add(int(row["_openSlotCostId"]))
        kept = {}
        for row in cost_rows:
            try:
                rid = int(row.get("_id"))
            except (TypeError, ValueError):
                continue
            if rid in need:
                kept[str(rid)] = nonzero(row)
        found["cost"] = kept
        print("cost 过滤：需要 %d 行，找到 %d 行" % (len(need), len(kept)))

    p = OUT
    data = json.load(open(p, encoding="utf-8"))
    for k, v in found.items():
        old = len(data.get(k) or {})
        data[k] = v
        print("写入 %s: 旧 %d -> 新 %d" % (k, old, len(v)))
    with open(p, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
    print("写出 %s (%.2f MB)" % (p, os.path.getsize(p) / 1048576.0))

    ss = data.get("star_stone") or {}
    for k in sorted(ss, key=int)[:5]:
        print(" star_stone", k, json.dumps(ss[k], ensure_ascii=False))
    sp = data.get("star_plate") or {}
    groups = sorted({int((r or {}).get("_roleGroup") or 0)
                     for r in sp.values()})
    print("star_plate role_groups:", groups[:40], "count:", len(groups))
    for k in sorted(sp, key=int)[:3]:
        print(" star_plate", k, json.dumps(sp[k], ensure_ascii=False)[:300])
    ie = data.get("item_exp") or {}
    for k in sorted(ie, key=int)[:5]:
        print(" item_exp", k, json.dumps(ie[k], ensure_ascii=False))


if __name__ == "__main__":
    main()
