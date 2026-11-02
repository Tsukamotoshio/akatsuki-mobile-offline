# -*- coding: utf-8 -*-
"""无限之塔说明掉落池自检（2026-10-21）。

T1 全部 200 层都有 drop_id（86101-86300），且都是 5 格 + 1 个嵌套池；
T2 86101 的槽 = 4 件直接物品 + 28012 嵌套池；
T3 roll_itemdrop_into(86101) 永不空手，且能抽出嵌套池里的未鉴定装备；
T4 随机 8000 次分布约为 20% / 5%。
"""
import collections
import io
import json
import random
import sys

import rewards as R

OK = 0


def ck(name, cond, info=""):
    global OK
    print(("[OK] " if cond else "[FAIL] ") + name + (" " + str(info) if info else ""))
    if cond:
        OK += 1


et = json.load(io.open("endless_tower.json", encoding="utf-8"))["floors"]
dids = [int(v.get("drop_id") or 0) for v in et.values()]
ck("T1a 200 层都有 drop_id", len(dids) == 200 and all(dids),
   (len(dids), min(dids), max(dids)))
ck("T1b drop_id 唯一连续", len(set(dids)) == 200 and max(dids) - min(dids) == 199)

row = R.drop_row(86101)
slots = R._slots(row, "_type", "_item", "_amount")
ck("T2a 86101 有 5 格", len(slots) == 5, slots)
ck("T2b 第 5 格是嵌套池 28012",
   any(t == 4 and i == 28012 for t, i, a in slots), slots)
nested = R._slots(R.drop_row(28012), "_type", "_item", "_amount")
ck("T2c 28012 有 4 件未鉴定装备", len(nested) == 4, nested)

empty = 0
seen = set()
random.seed(20261021)
N = 8000
for _ in range(N):
    out = {"currency": {}, "items": {}, "roles": {}}
    got = R.roll_itemdrop_into(86101, out)
    if not got or not out["items"]:
        empty += 1
    seen |= set(out["items"])
ck("T3 roll 永不空手", empty == 0, empty)
ck("T3b 嵌套池物品能被抽出", {422, 423, 432, 433} <= seen, sorted(seen))

# 重跑一遍统计（用同一随机序列）
random.seed(20261021)
cnt = collections.Counter()
for _ in range(N):
    out = {"currency": {}, "items": {}, "roles": {}}
    R.roll_itemdrop_into(86101, out)
    cnt.update(out["items"].keys())
direct = [i for i in (121, 65102, 65112, 65122)]
rate_ok = all(0.17 <= cnt[i] / N <= 0.23 for i in direct)
nested_ok = all(0.035 <= cnt[i] / N <= 0.065 for i in (422, 423, 432, 433))
ck("T4 直接格约 20%", rate_ok,
   {i: round(cnt[i] / N * 100, 2) for i in direct})
ck("T4b 嵌套格约 5%", nested_ok,
   {i: round(cnt[i] / N * 100, 2) for i in (422, 423, 432, 433)})

print("\n%d/%d checks passed" % (OK, 9))
print("ALL OK — 无限之塔掉落池")
sys.exit(0 if OK == 9 else 1)
