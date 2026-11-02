"""
查 airship_upgrade 表：哪个 shipRank 对应哪个 shipModel。
用途：客户端要的飞艇场景是 scene_a{shipModel:00}，我们手上只有 a03（模型3）。
"""
import os
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

for f in sorted(os.listdir(os.path.join(ROOT, "webroot", "design"))):
    if not f.endswith(".unity3d"):
        continue
    p = os.path.join(ROOT, "webroot", "design", f)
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
        if (d.get("m_Name") or "").lower() != "airship_upgrade":
            continue
        rows = d.get("_rows") or []
        print(f"来自 {f}，共 {len(rows)} 行")
        first = {}
        for r in rows:
            sm = r.get("_shipModel")
            if sm not in first:
                first[sm] = r.get("_shipRank")
        print("shipModel -> 首次出现的 shipRank:", first)
        for sm in sorted(first):
            ranks = [r.get("_shipRank") for r in rows if r.get("_shipModel") == sm]
            print(f"  模型 {sm}: shipRank 范围 {min(ranks)} ~ {max(ranks)} ({len(ranks)} 级)")
        raise SystemExit
