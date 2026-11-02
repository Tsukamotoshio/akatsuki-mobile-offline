"""离线生成教学用训练表 servers/role_training.json。

来源：design 表 `role_training`（DesignRoleTrainingRow: group/lv/xp/currency_type/
currency_amount）+ role 表的 _trainingGroup（角色 -> 训练组）。

用途：熟練度訓練（panel_training 教官選択 → Confirm）的服务器侧结算——
客户端 PlayerRole.CalcTrainingResult 对每个"被消耗角色"按
`role_training(该角色.trainingGroup, 该角色.level)` 取 Xp（经验）与
CurrencyAmount（米拉费用）求和；我们按同一张表算，保证同步回来的一致。

输出格式：
  {"rows": {"<group>|<lv>": [xp, cur_type, cur_amount], ...},
   "groups": {"<role_id>": <trainingGroup>, ...}}

用法： uv run --with UnityPy python servers/build_role_training.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "role_training.json")


def main():
    f, rows = P.table("role_training")
    out_rows = {}
    for k, r in rows.items():
        g = int(r.get("_group") or 0)
        lv = int(r.get("_lv") or 0)
        if not g or not lv:
            continue
        out_rows["%s|%s" % (g, lv)] = [int(r.get("_xp") or 0),
                                      int(r.get("_currency_type") or 0),
                                      int(r.get("_currency_amount") or 0)]
    print("role_training %d 行 from %s" % (len(out_rows), f))

    f2, rrows = P.table("role")
    groups = {}
    for k, r in rrows.items():
        g = int(r.get("_trainingGroup") or r.get("_training_group") or 0)
        if g:
            groups[str(int(k))] = g
    print("role 表 trainingGroup %d 个 from %s" % (len(groups), f2))

    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump({"rows": out_rows, "groups": groups}, fp,
                  ensure_ascii=False, separators=(",", ":"))
    print("已写", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
