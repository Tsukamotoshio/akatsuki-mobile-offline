# -*- coding: utf-8 -*-
"""构建 servers/monster_book_map.json（role_id → 魔獣図鑑 条目 id）。

魔獣図鑑 = booktabs 60001-60016（_text=怪名文本，_param=role_model_info id）。
role._modelInfo == booktabs._param → 该 role 归属此图鉴条目。
另核查：role._orbment 的取值与 orbment 表结构（回路面板）。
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

txt = {r["_id"]: (r.get("_text") or "") for r in tabs["text"]}


def rows_of(name):
    raw = tabs.get(name)
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = list(raw.values())
    return raw


# ---- booktabs 60001-60016 → param ----
book = {}
for r in rows_of("booktabs"):
    bid = int(r.get("_id") or 0)
    if 60001 <= bid <= 60016:
        book[bid] = int(r.get("_param") or 0)
print("図鑑条目:", len(book), sorted(book))

# ---- 全部魔物条目（maintitle=3, titlelevel=3）：_param == role id ----
allrows = rows_of("booktabs")
role2bid = {}
n_entry = 0
for r in allrows:
    if int(r.get("_maintitle") or 0) != 3 or int(r.get("_titlelevel") or 0) != 3:
        continue
    rid = int(r.get("_param") or 0)
    bid = int(r.get("_id") or 0)
    if rid and bid:
        n_entry += 1
        if rid not in role2bid or bid < role2bid[rid]:
            role2bid[rid] = bid
print("魔物条目(level3):", n_entry, " 映射 role 数:", len(role2bid))

# 样张：序章怪
for rid in (310011, 100101, 310015, 106026, 5901, 8101, 330111):
    print("  role", rid, "→ bid", role2bid.get(rid))

outp = os.path.join(ROOT, "servers", "monster_book_map.json")
with io.open(outp, "w", encoding="utf-8") as f:
    json.dump({str(k): v for k, v in sorted(role2bid.items())}, f,
              ensure_ascii=False, separators=(",", ":"))
print("已写:", outp, len(role2bid), "条")

# ---- orbment 核查 + 导出默认槽位 ----
orb = rows_of("orbment")
print("\norbment 表行数:", len(orb))
if orb:
    r0 = orb[0]
    print("orbment 行字段:", sorted(r0.keys()))
    print("样例:", r0)

defaults = {}
for r in orb:
    oid = int(r.get("_id") or 0)
    if not oid:
        continue
    ranks = {}
    for i, v in enumerate(r.get("_slotDefaultRanks") or []):
        v = int(v or 0)
        if v:
            ranks[str(i)] = v
    defaults[str(oid)] = {"ranks": ranks}
outp2 = os.path.join(ROOT, "servers", "orbment_defaults.json")
with io.open(outp2, "w", encoding="utf-8") as f:
    json.dump(defaults, f, ensure_ascii=False, separators=(",", ":"))
n_rk = sum(1 for v in defaults.values() if v["ranks"])
print("已写:", outp2, len(defaults), "条（有默认槽 rank 的", n_rk, "条）")

# role → orbment id（server 端 design_data.json 的 role 行是精简子集，没有
# _orbment 字段——回路面板要用，单独导出成静态表）
role_orb = {}
for r in rows_of("role"):
    rid = int(r.get("_id") or 0)
    oid = int(r.get("_orbment") or 0)
    if rid and oid:
        role_orb[str(rid)] = oid
outp3 = os.path.join(ROOT, "servers", "role_orbment_map.json")
with io.open(outp3, "w", encoding="utf-8") as f:
    json.dump(role_orb, f, ensure_ascii=False, separators=(",", ":"))
print("已写:", outp3, len(role_orb), "条 (role 67 ->", role_orb.get("67"), ")")
r67 = None
for r in rows_of("role"):
    if int(r.get("_id") or 0) == 67:
        r67 = r
        break
if r67:
    print("\nrole 67 _orbment =", r67.get("_orbment"))
role_orb = set()
for r in rows_of("role"):
    v = int(r.get("_orbment") or 0)
    if v:
        role_orb.add(v)
orb_ids = set(int(r.get("_id") or 0) for r in orb)
miss = sorted(role_orb - orb_ids)
print("role 引用的 orbment id 数:", len(role_orb), " 不在 orbment 表的:", miss[:10])
