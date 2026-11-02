# -*- coding: utf-8 -*-
"""从 design challenge_reward 生成 challenge_reward.json（服务器奖励表）。"""
import os, sys, json, io
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table

# 2026-10-31 用户：世界/工会目标档位下调（与
# tools/challengefix/apply_challenge_thresholds.py 保持一致）。
# design 基础包仍是官服旧档位，重导时用这套覆盖，避免旧值被写回。
THRESHOLDS = {
    11: (3000, 7999), 12: (8000, 19999), 13: (20000, 39999),
    14: (40000, 69999), 15: (70000, 99999), 16: (100000, 2000000000),
    111: (300, 599), 112: (600, 1199), 113: (1200, 1999),
    114: (2000, 2999), 115: (3000, 3999), 116: (4000, 5499),
    117: (5500, 6999), 118: (7000, 7999), 119: (8000, 2000000000),
}

_, T = table("challenge_reward")
fight = None
share = []
guild = []
for rid in sorted(T.keys(), key=lambda x: int(x)):
    row = T[rid]
    typ = int(row.get("_rewardType") or 0)
    lower = int(row.get("_lower") or 0)
    upper = int(row.get("_upper") or 0)
    ids = row.get("_idList") or []
    cnts = row.get("_countList") or []
    items = []
    for i in range(min(len(ids), len(cnts))):
        iid = int(ids[i] or 0)
        cnt = int(cnts[i] or 0)
        if iid > 0 and cnt > 0:
            items.append([iid, cnt])
    if int(rid) in THRESHOLDS:
        lower, upper = THRESHOLDS[int(rid)]
    block = {"id": int(rid), "lower": lower, "upper": upper, "items": items}
    if typ == 4 and fight is None:
        fight = items
    elif typ == 3:
        share.append(block)
    elif typ == 5:
        guild.append(block)
share.sort(key=lambda b: b["lower"])
guild.sort(key=lambda b: b["lower"])
out = {"fight": fight or [], "share": share, "guild": guild}
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "challenge_reward.json")
io.open(p, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, indent=1))
print(p)
print(json.dumps(out, ensure_ascii=False, indent=1))