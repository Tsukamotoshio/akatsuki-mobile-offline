# -*- coding: utf-8 -*-
"""重建 servers/orbment_defaults.json（回路槽位：默认 rank + 开封/强化消耗 + EP）。

（原为 _incoming 下的一次性脚本，2026-10-16 收编进 servers/ 随生成链一起维护。）

2026-10-11 修复 + 扩展：
  1) **修 0 基/1 基错位**：原导出用数组下标（0..5）当槽号，但客户端
     DesignOrbmentRow.ParseSlots 是 `key = i + 1`（槽号 1..6，IsValidSlot
     也是 1..6）。错位导致默认解锁槽对不上官方（如 orbment 102 官方解锁
     槽 1/5/6，错位后客户端显示 4/5 且 0 键被丢弃）。
  2) 新增 _slotCostsOnUnlock / _slotEpsOnUnlock / _slotCostsOnUpgrade /
     _slotEpsOnUpgrade（升级消耗字符串按 rank 逗号分隔 → 导出成 int 列表），
     以及顶层 "_costs"（被引用到的 cost 表行：curr=[(type,amount)] /
     item=[(itemId,amount)]），供服务器侧开封/强化扣费和客户端侧提示对齐。

输出格式（servers/orbment_defaults.json）：
  {"102": {"ranks": {"1":1,"5":1,"6":1},          # 槽号(1基) -> 默认 rank
           "unlock_costs": {"4": 150001, ...},     # 槽 -> 开封 cost id
           "unlock_eps":  {"2": 10, ...},          # 槽 -> 开封 EP 加成
           "upgrade_costs": {"1": [150011], ...},  # 槽 -> 每级 cost id 列表
           "upgrade_eps":   {"1": [37], ...}},     # 槽 -> 每级 EP 加成
   ...,
   "_costs": {"150001": {"curr": [[32,20],...], "item": []}}}

用法: uv run --with UnityPy python servers/build_orbment_data.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")

tabs = {}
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
            if nm and d.get("_rows") is not None and nm not in tabs:
                tabs[nm] = d["_rows"]


def rows_of(name):
    raw = tabs.get(name)
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = list(raw.values())
    return raw


def split_ints(s):
    return [int(x) for x in str(s or "").replace(" ", "").split(",") if x]


orb = rows_of("orbment")
print("orbment 表行数:", len(orb))

out = {}
ref_costs = set()
for r in orb:
    oid = int(r.get("_id") or 0)
    if not oid:
        continue
    ent = {}

    ranks = {}
    arr = r.get("_slotDefaultRanks") or []
    for i, v in enumerate(arr):
        v = int(v or 0)
        if v:
            ranks[str(i + 1)] = v          # ⚠️ 1 基：数组下标 i → 槽 i+1
    if ranks:
        ent["ranks"] = ranks

    uc, ue = {}, {}
    arr = r.get("_slotCostsOnUnlock") or []
    for i, v in enumerate(arr):
        v = int(v or 0)
        if v:
            uc[str(i + 1)] = v
            ref_costs.add(v)
    arr = r.get("_slotEpsOnUnlock") or []
    for i, v in enumerate(arr):
        v = int(v or 0)
        if v:
            ue[str(i + 1)] = v
    if uc:
        ent["unlock_costs"] = uc
    if ue:
        ent["unlock_eps"] = ue

    gc, ge = {}, {}
    arr = r.get("_slotCostsOnUpgrade") or []
    for i, s in enumerate(arr):
        lst = split_ints(s)
        if any(lst):
            lst = [x for x in lst]         # 0 也保留（占位：该级不消耗？按原样）
            gc[str(i + 1)] = lst
            ref_costs.update(x for x in lst if x)
    arr = r.get("_slotEpsOnUpgrade") or []
    for i, s in enumerate(arr):
        lst = split_ints(s)
        if any(lst):
            ge[str(i + 1)] = lst
    if gc:
        ent["upgrade_costs"] = gc
    if ge:
        ent["upgrade_eps"] = ge

    out[str(oid)] = ent

print("已导出 orbment 条数:", len(out), " 引用 cost id:", sorted(ref_costs))

# ---- cost 表：只导被引用的行 ----
costs = {}
for r in rows_of("cost"):
    cid = int(r.get("_id") or 0)
    if cid not in ref_costs:
        continue
    curr, item = [], []
    ts = r.get("_currType") or []
    ams = r.get("_currAmount") or []
    for i, t in enumerate(ts):
        t = int(t or 0)
        a = int(ams[i]) if i < len(ams) else 0
        if t and a:
            curr.append([t, a])
    ids = r.get("_itemId") or []
    ams2 = r.get("_itemAmount") or []
    for i, x in enumerate(ids):
        x = int(x or 0)
        a = int(ams2[i]) if i < len(ams2) else 0
        if x and a:
            item.append([x, a])
    costs[str(cid)] = {"curr": curr, "item": item}

missing = sorted(ref_costs - {int(k) for k in costs})
if missing:
    print("!! cost 表缺失:", missing)
print("已导出 cost 行:", len(costs))
for k in sorted(costs, key=int):
    print("  cost", k, costs[k])

out["_costs"] = costs

dst = os.path.join(ROOT, "servers", "orbment_defaults.json")
with io.open(dst, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
print("已写:", dst)

# ---- 抽查 ----
for oid in ("102", "103", "215"):
    print(oid, "=>", json.dumps(out.get(oid), ensure_ascii=False))
