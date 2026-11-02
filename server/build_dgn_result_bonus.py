# -*- coding: utf-8 -*-
"""导出 dgn_result（客户端 design_2 表）→ servers\\dgn_result_bonus.json。

⑮⁵（2026-10-15）：探索地通关「クリアボーナス → 翻牌」的数据源。
dgn_result 是**客户端表**（design_data.json 里没有）——之前只在实机报文层面
见过 resultPrizeType 的作用，本轮把全表导出成服务器可读的小 json：
    {resultId: {"gift": "10901,10701,11001,11001", ..., "cards": {...}}}
服务器在探索地摸球通关时按 section._resultId 查表：_giftString 非空 →
解析送奖 + 259 resultPrizeType=1 + giftJson（客户端翻牌卡面 = _giftCardName）。
用法：uv run --with "UnityPy==1.25.4" python servers\\build_dgn_result_bonus.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

import UnityPy

rows = None
src = None
for r, _, fs in os.walk(os.path.join(ROOT, "webroot", "design")):
    for f in sorted(fs):
        try:
            env = UnityPy.load(os.path.join(r, f))
        except Exception:
            continue
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            if (d.get("m_Name") or "").lower() == "dgn_result":
                rows = d.get("_rows") or []
                src = f
                break
        if rows is not None:
            break
    if rows is not None:
        break

assert rows, "dgn_result 表没找到"
out = {}
for r in rows:
    rid = int(r.get("_id") or 0)
    if not rid:
        continue
    out[str(rid)] = {
        "gift": r.get("_giftString") or "",
        "explore": r.get("_exploreString") or "",
        "rare": r.get("_rareExploreString") or "",
        "evt": r.get("_evtLvBufferString") or "",
        "giftCard": r.get("_giftCardName") or "",
        "exploreCard": r.get("_exploreCardName") or "",
        "rareCard": r.get("_rareExploreCardName") or "",
        "evtCard": r.get("_evtLvBufferCardName") or "",
    }
dst = os.path.join(HERE, "dgn_result_bonus.json")
with io.open(dst, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

nonempty = [k for k, v in out.items() if v["gift"]]
print("rows=%d (from %s)  non-empty gift=%d" % (len(out), src, len(nonempty)))
print("saved", dst)
for k in ("5001", "5003", "3201", "3202", "3203", "3204", "50051", "5007"):
    v = out.get(k)
    print("  [%s] gift=%r giftCard=%r" % (k, (v or {}).get("gift"), (v or {}).get("giftCard")))
