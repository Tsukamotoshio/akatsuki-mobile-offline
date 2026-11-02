# -*- coding: utf-8 -*-
"""导出当前生效的お知らせ（bulletin）页 → servers/bulletin_pages.json。

供 tools/studio/banner_tab.py 显示「当前公告页」（只列 bulletin 真正引用的
banner，而不是 banner 目录里的全部 PNG）。

生效优先级：webroot_fix > webroot_cn > webroot（与补丁服叠加一致）。
用法（stageA 目录）：
    uv run --offline --with "UnityPy==1.25.4" python servers/build_bulletin_pages.py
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

OUT = os.path.join(HERE, "bulletin_pages.json")


def pick(rel):
    for root in ("webroot_fix", "webroot_cn", "webroot"):
        p = os.path.join(ROOT, root, rel.replace("/", os.sep))
        if os.path.exists(p):
            return p
    return None


def table(path, name):
    if not path:
        return {}
    env = UnityPy.load(path)
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if (d.get("m_Name") or "") == name:
            return d
    return {}


def main():
    d1 = table(pick("design/design_1.unity3d"), "bulletin")
    d6 = table(pick("design/design_6.unity3d"), "sprite")
    smap = {}
    for r in d6.get("_rows") or []:
        try:
            smap[int(r.get("_id") or 0)] = str(r.get("_sprite") or "")
        except (TypeError, ValueError):
            continue
    pages = []
    for r in d1.get("_rows") or []:
        try:
            bid = int(r.get("_banner") or 0)
            pages.append({
                "id": int(r.get("_id") or 0),
                "order": int(r.get("_order") or 0),
                "banner": bid,
                "sprite": smap.get(bid, ""),
                "desc": r.get("_desc") or "",
            })
        except (TypeError, ValueError):
            continue
    pages.sort(key=lambda x: (x["order"], x["id"]))
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump({"pages": pages}, f, ensure_ascii=False, indent=1)
    print("写出 %s：%d 页" % (OUT, len(pages)))
    for p in pages:
        print("  id=%s order=%s banner=%s %s | %s"
              % (p["id"], p["order"], p["banner"], p["sprite"],
                 p["desc"].replace("\n", " / ")[:60]))


if __name__ == "__main__":
    main()
