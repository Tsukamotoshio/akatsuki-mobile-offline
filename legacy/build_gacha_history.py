# -*- coding: utf-8 -*-
"""导出历史客户端快照里的「已下线活动卡池」→ servers/gacha_history.json。

背景（2026-10-21）：
  终版 `gacha_box` 表只剩 2 个活动支援盒（1 教学 / 1321），历史活动池在
  每次版本更新时被删掉。但用户保存了若干历史客户端 design 快照
  （`C:\\Users\\user\\Desktop\\Akatuki解包\\...`），里面还留着当时在开的
  活动池 gacha_box / gacha（角色组）/ gacha_method（价格）。

  本脚本只导出**终版 gacha_boxes.json 里不存在的盒子**（跳过 3700 个
  日替/友情盒），供 `tools/gacha_cfg` 的「历史卡池」页签展示：
    * 每个盒子的完整数据（期间/限定/组/价格/概率/封面/目标角色）；
    * 对应角色池（稀有度 → [[roleID, 组内权重], ...]）；
    * 封面 sprite 名（design sprite 表）。

已知快照（目录名 = 用户存档命名）：
    11.18文件    → 2020-11-18：活动盒 715 / 720 / 724 / 725
    2023.8.22    → 2023-08-22：活动盒 1214 / 1215 / 1220 / 1221
    2023.8.30    → 2023-08-30：活动盒 1225-1232

⚠️ 其他目录（11.26/12.2/…/2023.8.23）只含局部补丁文件，没有 gacha 表。

⚠️ banner 精灵名（ui_gacha_banner_101 等）在终版资源里可能已被后续活动
   复用——工具里显示的图不一定是当年那张，仅作位置/风格参考。

用法（stageA 目录）：
  uv run --offline --with UnityPy==1.25.4 python servers\\build_gacha_history.py
  快照根目录可用环境变量 AKATSUKI_SNAPSHOT_ROOT 覆盖。
"""
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: F401
import UnityPy

OUT = os.path.join(HERE, "gacha_history.json")
FINAL = os.path.join(HERE, "gacha_boxes.json")
BASE = os.environ.get(
    "AKATSUKI_SNAPSHOT_ROOT",
    r"C:\Users\user\Desktop\Akatuki解包")
SNAPSHOTS = [
    ("2020-11-18", "11.18文件"),
    ("2023-08-22", "2023.8.22"),
    ("2023-08-30", "2023.8.30"),
]
DESIGN_RE = re.compile(r"^design_\d+\.unity3d$")
RATIO_KEYS = ("_n_ratio", "_hn_ratio", "_r_ratio", "_sr_ratio",
              "_ssr_ratio", "_ur_ratio", "_le_ratio")


def _find_tables(folder):
    """扫描目录下所有 design_N.unity3d，返回四张表（首个命中）。"""
    out = {}
    for f in sorted(os.listdir(folder)):
        if not DESIGN_RE.match(f):
            continue
        try:
            env = UnityPy.load(os.path.join(folder, f))
        except Exception:
            continue
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            name = (d.get("m_Name") or "").lower()
            if name in ("gacha_box", "gacha", "gacha_method", "sprite"):
                out[name] = d.get("_rows") or []
    return out


def _method_info(rows_by_id, mid):
    m = rows_by_id.get(int(mid or 0))
    if not m:
        return None
    return {
        "numberA": int(m.get("_numberA") or 0),
        "numberB": int(m.get("_numberB") or 0),
        "priceType": int(m.get("_priceType") or 0),
        "priceA": int(m.get("_priceA") or 0),
        "priceB": int(m.get("_priceB") or 0),
    }


def _merge_pool(gacha_rows):
    """gacha 表行 → {rarity: [[roleID, ratio], ...]}（与 build_gacha_boxes 一致）。"""
    pool = {}
    for row in gacha_rows:
        rar = str(int(row.get("_gachaRarity") or 0))
        roles = row.get("_role") or []
        ratios = row.get("_roleRatio") or []
        bucket = pool.setdefault(rar, [])
        for i, rid in enumerate(roles):
            if not rid:
                continue
            ratio = int(ratios[i]) if i < len(ratios) and ratios[i] else 1
            bucket.append([int(rid), ratio])
    return pool


def main():
    if not os.path.isdir(BASE):
        raise SystemExit("快照根目录不存在：%s" % BASE)
    try:
        with io.open(FINAL, encoding="utf-8") as f:
            final = json.load(f)
    except (OSError, ValueError):
        final = {}
    final_ids = {int(b.get("id") or 0) for b in final.get("boxes") or []}

    out_boxes = []
    seen = set()
    sources = []
    for label, folder_name in SNAPSHOTS:
        folder = os.path.join(BASE, folder_name)
        if not os.path.isdir(folder):
            print("跳过（不存在）：%s" % folder)
            continue
        t = _find_tables(folder)
        boxes = t.get("gacha_box") or []
        if not boxes:
            print("跳过（无 gacha_box）：%s" % folder_name)
            continue
        gacha = t.get("gacha") or []
        methods = {}
        for r in t.get("gacha_method") or []:
            mid = int(r.get("_id") or 0)
            if mid:
                methods[mid] = r
        sprite = {}
        for r in t.get("sprite") or []:
            nm = r.get("_sprite") or ""
            if nm.startswith("ui_gacha_banner_"):
                sprite[int(r.get("_id") or 0)] = nm
        groups = {}
        for r in gacha:
            g = int(r.get("_gachaGroupId") or 0)
            if g:
                groups.setdefault(g, []).append(r)
        n_added = 0
        for b in boxes:
            bid = int(b.get("_id") or 0)
            btype = int(b.get("_gachaType") or 0)
            if not bid or bid in final_ids or bid in seen:
                continue
            if btype == 3:
                continue                       # 日替/友情盒不导
            seen.add(bid)
            g = int(b.get("_gachaGroupId") or 0)
            mid = int(b.get("_gachaMethod") or 0)
            mid2 = int(b.get("_gachaMethod2") or 0)
            cover = int(b.get("_boxCover") or 0)
            out_boxes.append({
                "id": bid,
                "snapshot": label,
                "snapshot_folder": folder_name,
                "type": btype,
                "start": str(b.get("_startTime") or ""),
                "end": str(b.get("_endTime") or ""),
                "limited": int(b.get("_boxLimited") or 0),
                "group": g,
                "method": mid,
                "method2": mid2,
                "order": int(b.get("_order") or 0),
                "box_type": int(b.get("_boxType") or 0),
                "last_one": int(b.get("_lastOne") or 0),
                "progress_price": int(b.get("_progressPrice") or 0),
                "rates": {str(i + 1): int(b.get(k) or 0)
                          for i, k in enumerate(RATIO_KEYS)},
                "cover": cover,
                "cover_sprite": sprite.get(cover, ""),
                "targets": [int(x) for x in (b.get("_gachaTarget") or [])
                            if x],
                "target_pics": [int(x) for x in
                                (b.get("_gachaTargetPic") or []) if x],
                "pool": _merge_pool(groups.get(g) or []),
                "price": _method_info(methods, mid),
                "price2": _method_info(methods, mid2) if mid2 else None,
            })
            n_added += 1
        sources.append({"label": label, "folder": folder_name,
                        "added": n_added})
        print("%s (%s)：新增 %d 个历史盒"
              % (label, folder_name, n_added))

    out_boxes.sort(key=lambda x: (x["snapshot"], x["order"], x["id"]))
    data = {"sources": sources, "boxes": out_boxes}
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("写出 %s：%d 个历史活动盒，%d 个快照"
          % (OUT, len(out_boxes), len(sources)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
