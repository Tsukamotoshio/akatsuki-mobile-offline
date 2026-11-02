# -*- coding: utf-8 -*-
"""导出角色/怪物的部署尺寸 → role_sizes.json。

design `role` 表 `_size`：0 = 1x1（EnDeploymentSize.One），
1 = 3x3（EnDeploymentSize.Three，中心格 ±1）。
击退/牵引的目的地必须按尺寸收缩边界，否则 3x3 大怪被推到 x=16 时
客户端 MapManager.MoveUnit 会越界（百烈撃卡死实锤）。

用法（cwd = stageA/servers）：
    uv run --offline python build_role_sizes.py
"""
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "role_sizes.json")


def main():
    import peek_quest as P
    _, roles = P.table("role")
    out = {}
    for rid, row in roles.items():
        try:
            out[str(int(rid))] = int(row.get("_size") or 0)
        except (TypeError, ValueError):
            continue
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"),
                  sort_keys=True)
    n3 = sum(1 for v in out.values() if v)
    print("role_sizes.json：%d 行（3x3 = %d）-> %s"
          % (len(out), n3, OUT))
    for rid in ("990300", "990301", "990302", "990303", "990304",
                "990305", "990306", "100128", "800672"):
        if rid in out:
            print(" ", rid, "size", out[rid])


if __name__ == "__main__":
    main()
