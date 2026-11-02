# -*- coding: utf-8 -*-
"""role -> role_model_info（怪物"种类"）。

用途（③⁸⁹c，2026-10-19）：每日讨伐的目标是**具体 role id**（如 100324
ボーンウォリアー）。探索地层是按 mob_group 皮肤挑 role，同一只怪在不同
区域/等级有多个 role 变体（100243 / 100324 同名同模型，只是 _levelManual
25 vs 37）。旧 pick_role 取"同皮肤最小 id"，于是西区画刷成了 100243，
玩家打的是**名字对的怪**，但击杀计数按 100324 匹配 → 永远不计数。
本表让服务器把"同 modelInfo 的变体"识别为同一种怪。

输出：servers/role_species.json = {roleId: modelInfoId}
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
import peek_quest as P

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "role_species.json")


def main():
    _, roles = P.table("role")
    out = {}
    for rid, row in roles.items():
        try:
            mid = int(row.get("_modelInfo") or 0)
        except (TypeError, ValueError):
            continue
        if mid:
            out[str(int(rid))] = mid
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("已写", OUT, "roles=%d" % len(out))
    for rid in (100243, 100324, 100244, 100325):
        print(" ", rid, "->", out.get(str(rid)))


if __name__ == "__main__":
    main()
