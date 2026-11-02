# -*- coding: utf-8 -*-
"""导出角色名 / 物品名缓存（给 tools/gacha_cfg 抽卡工具用）。

设计表里 role 行只有 _modelInfo（→ role_model_info._name 是文本 id），
没有直接名字；GUI 查名字每次开 UnityPy 太慢，所以一次性导出成 json。

输出 servers/role_names.json：
{
  "roles": { "<roleID>": {"name","rarity","group","avatar","non_regular"} },
  "items": { "<itemID>": {"name"} }
}

只用可操作角色（_roleGroup>0 且 _rarity>0）+ role_shop 里出现的角色，
避免把 14k 行敌人/试作行全导进来。

用法（stageA 目录）：
  uv run --offline --with "UnityPy==1.25.4" python servers\\build_role_name_cache.py
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: F401
import UnityPy

WEB = os.path.join(ROOT, "webroot", "design")
FIX = os.path.join(ROOT, "webroot_fix", "design")
TEXT = os.path.join(HERE, "text_full.json")
OUT = os.path.join(HERE, "role_names.json")
SHOP = os.path.join(HERE, "role_shop.json")
ADV = os.path.join(HERE, "role_advance.json")


def _rows(path, want):
    env = UnityPy.load(path)
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if (d.get("m_Name") or "").lower() == want:
            return d.get("_rows") or []
    return []


def _first_rows(want, files):
    """先在 webroot_fix 叠加里找，再回落 webroot。"""
    for base in (FIX, WEB):
        for fn in files:
            p = os.path.join(base, fn)
            if not os.path.exists(p):
                continue
            rows = _rows(p, want)
            if rows:
                return rows
    return []


def main():
    with io.open(TEXT, encoding="utf-8") as f:
        tx = json.load(f)
    roles = {int(r["_id"]): r for r in _first_rows(
        "role", ["design_4.unity3d"])}
    mis = {int(r["_id"]): r for r in _first_rows(
        "role_model_info", ["design_5.unity3d"])}
    items = {int(r["_id"]): r for r in _first_rows(
        "item", ["design_3.unity3d"])}
    adv = {}
    try:
        with io.open(ADV, encoding="utf-8") as f:
            adv = json.load(f).get("roles") or {}
    except (OSError, ValueError):
        pass
    # role_shop 里出现的 role（含原表特殊角色）必须带上
    shop_ids = set()
    try:
        with io.open(SHOP, encoding="utf-8") as f:
            for r in json.load(f).get("rows") or []:
                shop_ids.add(int(r.get("role") or 0))
    except (OSError, ValueError):
        pass

    out_roles = {}
    for rid, r in roles.items():
        group = int(r.get("_roleGroup") or 0)
        rarity = int(r.get("_rarity") or 0)
        if group <= 0 or rarity <= 0:
            if rid not in shop_ids:
                continue
        mi = mis.get(int(r.get("_modelInfo") or 0)) or {}
        name = tx.get(str(int(mi.get("_name") or 0))) or ""
        if not name and rid not in shop_ids:
            continue
        a = adv.get(str(rid)) or {}
        out_roles[str(rid)] = {
            "name": name,
            "rarity": rarity,
            "group": group,
            "avatar": int(r.get("_avatarId") or 0),
            "non_regular": int(a.get("non_regular") or 0),
        }

    out_items = {}
    for iid, it in items.items():
        name = tx.get(str(int(it.get("_itemName") or 0))) or ""
        if name:
            out_items[str(iid)] = {"name": name}

    data = {
        "_note": "build_role_name_cache.py 生成；roles 只含可操作行+role_shop 行",
        "roles": out_roles,
        "items": out_items,
    }
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("role_names.json: roles %d / items %d -> %s (%.1f KB)"
          % (len(out_roles), len(out_items), OUT, os.path.getsize(OUT) / 1024.0))
    for probe in ("62112", "62101", "201", "302", "11", "1000"):
        print("  role", probe, out_roles.get(probe))
    for probe in ("1000", "1358", "1362"):
        print("  item", probe, out_items.get(probe))
    return 0


if __name__ == "__main__":
    sys.exit(main())
