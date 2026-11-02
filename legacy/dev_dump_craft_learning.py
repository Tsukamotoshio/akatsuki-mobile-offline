# -*- coding: utf-8 -*-
"""craft_learning 全量 → servers/craft_learning.json。

结构：{str(craft_group): [[skill_id, min_rarity], ...]} —— min_rarity 取所有
Condition==1(Rarity) 条件的 param 最大值（_cond1Param1 ... _cond3Param1）。
战技升级（ミッシィ 91/41 训练，2026-10-12 深夜7）用它挑"基础角色确实能有的
战技"（rarity 门槛内），保证客户端 PanelCraftUpgrade 的 old/new diff 可见。
输出: servers/craft_learning.json
用法: uv run --with UnityPy python servers/dev_craft_learning.py
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "craft_learning.json")


def main():
    rows = None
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
                if (d.get("m_Name") or "").lower() == "craft_learning":
                    rows = d.get("_rows") or []
                    break
            if rows is not None:
                break
        if rows is not None:
            break
    if rows is None:
        print("craft_learning not found!")
        return 1

    out = {}
    for row in rows:
        try:
            g = int(row.get("_group") or 0)
            s = int(row.get("_skill") or 0)
        except (TypeError, ValueError):
            continue
        if not g or not s:
            continue
        # 全条件导出（2026-10-12 深夜8 改：战技升级要按客户端 CheckCraftLearning
        # 过滤 —— 条件类型 CraftLearningCond：1=Rarity 2=Friendship 3=Aura
        # 4=Avatar 5=Equipment；行 = [skill, c1,p1, c2,p2, c3,p3] 保持表内顺序）
        out.setdefault(str(g), []).append([
            s,
            int(row.get("_condition1") or 0), int(row.get("_cond1Param1") or 0),
            int(row.get("_condition2") or 0), int(row.get("_cond2Param1") or 0),
            int(row.get("_condition3") or 0), int(row.get("_cond3Param1") or 0),
        ])
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("craft_learning %d 行 / %d 组 -> %s (%.1f KB)"
          % (len(rows), len(out), OUT, os.path.getsize(OUT) / 1024.0))
    print("  6601:", out.get("6601", [])[:8])
    return 0


if __name__ == "__main__":
    sys.exit(main())
