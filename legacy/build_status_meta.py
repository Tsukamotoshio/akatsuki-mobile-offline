# -*- coding: utf-8 -*-
"""导出 status_meta.json：status 表的 case/事件/计数上限（③⁷⁹g 莉夏被动）。

背景：`status_cases.json` 只有 add→case，而被动效果还需要 status 行里的
`_eventCounterCap`（戦闘不能回避/魔法無効の回数）与 `_caseParams` 默认值。
服务器没有 UnityPy，所以离线导出最小字段：

    servers\\status_meta.json = {"<status_id>": {
        "case": int, "caseParams": [6 int], "event": int,
        "eventCounterCap": int, "context": int, "iconId": int}}

只收 case 或 event 非 0 的行（约 1.4 万条里的有效子集）。

用法：uv run --offline --with UnityPy==1.25.4 python build_status_meta.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
import UnityPy  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "status_meta.json")

found = None
for r, _, fs in os.walk(DESIGN):
    for f in sorted(fs):
        p = os.path.join(r, f)
        try:
            env = UnityPy.load(p)
        except Exception:
            continue
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            if (d.get("m_Name") or "").lower() == "status":
                rows = d.get("_rows") or []
                if rows:
                    found = (f, rows)
        if found:
            break
    if found:
        break

assert found, "status 表没找到（webroot\\design 下）"
fname, rows = found
out = {}
for row in rows:
    case = int(row.get("_case") or 0)
    event = int(row.get("_event") or 0)
    if not case and not event:
        continue
    out[str(row["_id"])] = {
        "case": case,
        "caseParams": [int(x) for x in (row.get("_caseParams") or [])],
        "event": event,
        "eventCounterCap": int(row.get("_eventCounterCap") or 0),
        "context": int(row.get("_context") or 0),
        "iconId": int(row.get("_iconId") or 0),
    }
json.dump(out, open(OUT, "w", encoding="utf-8"),
          ensure_ascii=False, separators=(",", ":"))
print("来自 %s：%d 行 -> %s（%.1f KB）"
      % (fname, len(out), OUT, os.path.getsize(OUT) / 1024.0))
