# -*- coding: utf-8 -*-
"""城镇商店工具数据 + 物品图标导出（2026-10-21 用户第 2 条）。

产物：
  servers/shop_tool_data.json  — 商店/商品/全部物品（名称/说明/图标/价格）
  servers/_item_icons/*.png    — 139 个物品图标（按 sprite_name 去重）

数据来源（优先叠加目录，保证工具看到的是当前线上版本）：
  webroot_fix/design/design_5.unity3d  shop 表
  webroot_fix/design/design_1.unity3d  cost 表
  webroot_fix/design/design_3.unity3d  item / item_icon 表
  webroot_fix/design/design_6.unity3d  sprite 表（图标 id → 图集/精灵名）
  webroot_fix/design/design_7.unity3d  store 表（商店名）
  loc/text_cn.csv                      文本（优先中文，回退 text_full.json）
  webroot/ngui/atlases/nguiatlases_atlases_item_{1,2,3}.unity3d  物品图标图集

运行（stageA 目录）：
  uv run --offline --with UnityPy==1.25.4 python servers\\build_shop_tool_data.py
"""
import csv
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: F401
import UnityPy

WEB = os.path.join(ROOT, "webroot")
FIX = os.path.join(ROOT, "webroot_fix")
OUT = os.path.join(HERE, "shop_tool_data.json")
ICON_DIR = os.path.join(HERE, "_item_icons")
CN_CSV = os.path.join(ROOT, "loc", "text_cn.csv")
TEXT_FULL = os.path.join(HERE, "text_full.json")
ATLAS_DIR = os.path.join(WEB, "ngui", "atlases")

CURRENCY_NAMES = {
    1: "BC", 2: "BC(真实)", 16: "米拉",
    32: "地耀晶", 33: "水耀晶", 34: "火耀晶", 35: "风耀晶",
    36: "时耀晶", 37: "空耀晶", 38: "幻耀晶", 48: "友情",
}


def _design_path(name):
    """优先 webroot_fix 叠加，其次 webroot 原包。"""
    p = os.path.join(FIX, "design", name)
    if os.path.exists(p):
        return p
    return os.path.join(WEB, "design", name)


def _load_table(path, name):
    env = UnityPy.load(path)
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if (d.get("m_Name") or "").lower() == name.lower():
            return d.get("_rows") or []
    return []


def _text_maps():
    cn = {}
    ja = {}
    try:
        with io.open(CN_CSV, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    tid = int(row.get("id") or 0)
                except ValueError:
                    continue
                if tid:
                    cn[tid] = (row.get("zh") or "").strip()
                    ja[tid] = (row.get("ja") or "").strip()
    except OSError:
        pass
    try:
        with io.open(TEXT_FULL, encoding="utf-8") as f:
            full = json.load(f)
    except (OSError, ValueError):
        full = {}
    def tx(tid):
        try:
            tid = int(tid or 0)
        except (TypeError, ValueError):
            return ""
        return cn.get(tid) or full.get(str(tid)) or ja.get(tid) or ""
    return tx


def _icon_atlas():
    """sprite_name -> (bundle_idx, atlas_name, x, y, w, h)；同时导出 PNG。"""
    os.makedirs(ICON_DIR, exist_ok=True)
    found = {}
    images = {}
    for idx in (1, 2, 3):
        p = os.path.join(ATLAS_DIR, "nguiatlases_atlases_item_%d.unity3d" % idx)
        if not os.path.exists(p):
            continue
        env = UnityPy.load(p)
        objs = {o.path_id: o for o in env.objects}
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            sprites = d.get("mSprites") or []
            if not sprites:
                continue
            # UIAtlas 的纹理 = material → m_SavedProperties.m_TexEnvs[0].m_Texture
            mat = d.get("material") or {}
            mo = objs.get(mat.get("m_PathID"))
            img = None
            if mo is not None:
                try:
                    md = mo.read_typetree()
                    props = md.get("m_SavedProperties") or {}
                    te = (props.get("m_TexEnvs") or [{}])[0]
                    tex = (te[1].get("m_Texture") if len(te) > 1 else {}) or {}
                    to = objs.get(tex.get("m_PathID"))
                    if to is not None:
                        img = to.read().image
                except Exception:
                    img = None
            if img is None:
                continue
            aname = (md.get("m_Name") if mo is not None else "") or ""
            for s in sprites:
                nm = s.get("name") or ""
                if not nm or nm in found:
                    continue
                x, y = int(s.get("x") or 0), int(s.get("y") or 0)
                w, h = int(s.get("width") or 0), int(s.get("height") or 0)
                if w <= 0 or h <= 0:
                    continue
                found[nm] = (idx, aname, x, y, w, h)
                crop = img.crop((x, y, x + w, y + h))
                fn = nm.replace("/", "_").replace("\\", "_") + ".png"
                crop.save(os.path.join(ICON_DIR, fn))
    print("图标：%d 个 sprite（图集命中 %d 个 bundle）"
          % (len(found), len(set(v[0] for v in found.values()))))
    return found


def main():
    tx = _text_maps()
    shops_rows = _load_table(_design_path("design_5.unity3d"), "shop")
    cost_rows = _load_table(_design_path("design_1.unity3d"), "cost")
    item_rows = _load_table(_design_path("design_3.unity3d"), "item")
    sprite_rows = _load_table(_design_path("design_6.unity3d"), "sprite")
    store_rows = _load_table(_design_path("design_7.unity3d"), "store")
    print("表：shop %d / cost %d / item %d / sprite %d / store %d"
          % (len(shops_rows), len(cost_rows), len(item_rows),
             len(sprite_rows), len(store_rows)))

    sprites = {int(r.get("_id") or 0): r for r in sprite_rows}
    costs = {int(r.get("_id") or 0): r for r in cost_rows}
    stores = {int(r.get("_id") or 0): r for r in store_rows}
    items = {int(r.get("_id") or 0): r for r in item_rows}
    icons = _icon_atlas()

    def icon_of(item_id):
        it = items.get(int(item_id or 0)) or {}
        sid = int(it.get("_icon") or 0)
        sp = sprites.get(sid) or {}
        nm = sp.get("_sprite") or ""
        return nm.replace("/", "_").replace("\\", "_") + ".png" if nm else ""

    item_meta = {}
    for iid, it in items.items():
        item_meta[str(iid)] = {
            "name": tx(it.get("_itemName")),
            "desc": tx(it.get("_note1")),
            "desc2": tx(it.get("_note2")),
            "icon": icon_of(iid),
            "class": int(it.get("_class") or 0),
            "rarity": int(it.get("_rarity") or 0),
        }

    def cost_of(cid):
        r = costs.get(int(cid or 0)) or {}
        cur = [[int(t), int(a)] for t, a in
               zip(r.get("_currType") or [], r.get("_currAmount") or [])
               if int(t or 0) and int(a or 0)]
        itm = [[int(i), int(a)] for i, a in
               zip(r.get("_itemId") or [], r.get("_itemAmount") or [])
               if int(i or 0) and int(a or 0)]
        return cur, itm

    shops = {}
    for r in shops_rows:
        sid = int(r.get("_shopId") or 0)
        if not sid:
            continue
        shop = shops.setdefault(str(sid), {
            "id": sid, "name": "", "city": 0, "type": 0, "items": []})
        store = stores.get(sid) or {}
        if not shop["name"]:
            shop["name"] = tx(store.get("_textId")) or ("商店 %d" % sid)
            shop["city"] = int(store.get("_city") or 0)
            shop["type"] = int(store.get("_storeType") or 0)
        iid = int(r.get("_itemId") or 0)
        cur, itm = cost_of(r.get("_cost"))
        meta = item_meta.get(str(iid)) or {}
        shop["items"].append({
            "row": int(r.get("_id") or 0),
            "item": iid,
            "name": meta.get("name") or ("物品 %d" % iid),
            "desc": meta.get("desc") or "",
            "icon": meta.get("icon") or "",
            "ptype": int(r.get("_productType") or 0),
            "itype": int(r.get("_itemType") or 0),
            "order": int(r.get("_order") or 0),
            "amount": int(r.get("_amount") or 0),
            "proportion": int(r.get("_proportion") or 10000),
            "cost_id": int(r.get("_cost") or 0),
            "cost_curr": cur,
            "cost_items": itm,
        })
    for shop in shops.values():
        shop["items"].sort(key=lambda x: (x["order"], x["row"]))

    data = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "currency_names": {str(k): v for k, v in CURRENCY_NAMES.items()},
        "shops": shops,
        "items": item_meta,
    }
    tmp = OUT + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    print("写出 %s：商店 %d / 商品行 %d / 物品 %d"
          % (OUT, len(shops), sum(len(s["items"]) for s in shops.values()),
             len(item_meta)))
    # 抽样
    for sid in ("303", "11"):
        s = shops.get(sid)
        if s:
            print("  shop %s %s -> %d 项，首项 %s"
                  % (sid, s["name"], len(s["items"]), s["items"][0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
