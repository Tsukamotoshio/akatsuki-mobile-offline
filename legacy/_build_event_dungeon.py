# -*- coding: utf-8 -*-
"""一次性：从 design_2 抽 event_dungeon 表 → servers/event_dungeons.json。

供 handlers.h_event_dungeon 的 17/19（イベント探索列表）构建应答。
客户端 SetEventList（反编译 L326531）读形：
  { "<id>": {"1": startTime, "2": restTime, "3": [unlockStatus...],
             "4": waterLevel, "9": [passLimit...], "10": outTime,
             "5": {members…（仅 Type==2 读）} } }
"""
import collections
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 仓库根目录

env = UnityPy.load(os.path.join(BASE, "webroot", "design", "design_2.unity3d"))
tbl = None
for o in env.objects:
    try:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if (d.get("m_Name") or "") == "event_dungeon":
            tbl = d
    except Exception:
        pass
assert tbl, "event_dungeon 表未找到"

out = {}
types = collections.Counter()
for r in tbl["_rows"]:
    try:
        rid = int(r.get("_id"))
    except (TypeError, ValueError):
        continue
    ty = int(r.get("_type") or 0)
    types[(ty, int(r.get("_subtype") or 0))] += 1

    def split_ints(key):
        s = str(r.get(key) or "")
        vals = []
        for x in s.split(","):
            try:
                vals.append(int(x))
            except ValueError:
                pass
        return vals
    out[str(rid)] = {
        "name": int(r.get("_name") or 0),
        "type": ty,
        "subtype": int(r.get("_subtype") or 0),
        "instance": int(r.get("_instanceId") or 0),
        "banner1": int(r.get("_banner1") or 0),
        "banner2": int(r.get("_banner2") or 0),
        "unlock_cost": split_ints("_unlockCost"),
        "unlock_time": split_ints("_unlockTime"),
        "pass_limit": split_ints("_passLimit"),
        "sort": int(r.get("_bannerSortOrder") or 0),
    }

p = os.path.join(BASE, "servers", "event_dungeons.json")
json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False)
print("event_dungeons.json 写入 %d 行" % len(out))
print("type 分布:", dict(types))
print("抽查 id=1:", json.dumps(out.get("1"), ensure_ascii=False))
