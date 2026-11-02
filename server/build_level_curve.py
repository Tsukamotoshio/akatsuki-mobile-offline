"""生成 level_curve.json：玩家等级（level 表 id=1）1..110 每级升级所需 XP。

数据源：level(id=1, ival 1..110) -> level_ival(id)._xpCap。

用法: uv run --with UnityPy python servers/build_level_curve.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "level_curve.json")


def main():
    f, rows = P.table("level_ival")
    curve = {}
    for i in range(1, 111):
        r = rows.get(i)
        if r:
            curve[str(i)] = int(r.get("_xpCap") or 0)
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(curve, fp, ensure_ascii=False)
    total = sum(curve.values())
    print("wrote %s: %d levels, total-xp-to-max=%d (%.1fk)"
          % (OUT, len(curve), total, total / 1000.0))
    print("lv1..5 caps:", [curve[str(i)] for i in (1, 2, 3, 4, 5)])
    print("lv50 cap:", curve.get("50"))


if __name__ == "__main__":
    sys.exit(main())
