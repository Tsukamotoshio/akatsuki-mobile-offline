# -*- coding: utf-8 -*-
"""导出石英强化表（quartz 表）到 quartz_upgrade.json（2026-10-12 实装回路强化）。

客户端「强化」按钮（274 UpgradeQuartz → 531 UpgradeQuartz）的数据链
（反编译考证：Quartz.TestUpgrade / GetNextRankQuartz / 336660 的 531 处理）：
    item._param1 -> quartz 行 id
    quartz 行：_costOnUpgrade（cost 表 id）/ _xpOnUpgrade（大师石英满级 XP）/
              _rankOnUpgrade（**下一个 item id**，GetNextRankQuartz 用
              DesignItemForm.HasRow(RankOnUpgrade) 实锤）/ _type
              （客户端 QuartzType：1=Master 2=Slot —— 见类声明顺序
               None,Master,Slot）。
强化 = 花费 cost（货币/物品）+ 物品同槽替换为 _rankOnUpgrade。
大师石英（type=1）还要求 Xp >= XpCap（_xpOnUpgrade）——离线无 XP 系统，
服务器按未满处理（客户端本来也会把按钮置灰）。

输出（servers/quartz_upgrade.json）：
    {"quartz": {"18001": {"type":2,"rank":1,"cost":160401,"xp":0,
                          "next":308002}, ...},
     "_costs": {"160401": {"curr": [[32,75]], "item": []}, ...}}

用法: uv run --with UnityPy python servers/build_quartz_upgrade.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "quartz_upgrade.json")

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


quartz = {}
ref_costs = set()
for r in rows_of("quartz"):
    qid = int(r.get("_id") or 0)
    if not qid:
        continue
    cost = int(r.get("_costOnUpgrade") or 0)
    nxt = int(r.get("_rankOnUpgrade") or 0)
    if not cost and not nxt:
        continue
    quartz[str(qid)] = {
        "type": int(r.get("_type") or 0),
        "rank": int(r.get("_rank") or 0),
        "cost": cost,
        "xp": int(r.get("_xpOnUpgrade") or 0),
        "next": nxt,
    }
    if cost:
        ref_costs.add(cost)

print("quartz 行数:", len(quartz), "| 引用 cost id:", len(ref_costs))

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
    print("!! cost 表缺失:", missing[:20])

data = {"quartz": quartz, "_costs": costs}
with io.open(OUT, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
print("已写:", OUT, "（%.1f KB）" % (os.path.getsize(OUT) / 1024.0))

# 抽查：妨害石英 18001 / フォース 1101 / 下一级 18002
for qid in ("18001", "1101", "18002"):
    q = quartz.get(qid)
    c = (costs.get(str(q.get("cost"))) if q else None)
    print("quartz", qid, "=>", json.dumps(q, ensure_ascii=False),
          "| cost:", json.dumps(c, ensure_ascii=False))
