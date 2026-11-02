# -*- coding: utf-8 -*-
"""把 design role 表的 `_disband`（解雇退款ミラ）与 `_consumeContext`
（RoleConsumeContextFlag 位图：1=ConsumeOnDisband / 2=Advance / 4=Train /
8=Instruct）导出为 servers/role_disband.json，供解雇（S_ROLE 265）校验与
退款使用——游戏服没有 UnityPy，必须预导出。

用法: uv run --with UnityPy python servers/build_role_disband.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import peek_quest as P  # noqa: E402

OUT = os.path.join(HERE, "role_disband.json")


def main():
    _, roles = P.table("role")
    out = {}
    for k, r in roles.items():
        out[str(k)] = {
            "d": int(r.get("_disband") or 0),
            "c": int(r.get("_consumeContext") or 0),
        }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("导出 %d 行 -> %s（%.1f KB）" % (len(out), OUT,
                                          os.path.getsize(OUT) / 1024.0))
    # 抽查
    for rid in ("201", "302", "67", "2505", "62112"):
        print("  role %s: %s" % (rid, out.get(rid)))


if __name__ == "__main__":
    main()
