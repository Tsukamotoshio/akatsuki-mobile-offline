# -*- coding: utf-8 -*-
"""从 design challenge_reward 生成 challenge_reward.json（服务器奖励表）。"""
import os, sys, json, io
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table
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