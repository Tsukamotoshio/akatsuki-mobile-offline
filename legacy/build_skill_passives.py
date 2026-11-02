# -*- coding: utf-8 -*-
"""导出 skill_passives.json：battle_battlestart 技能行的链信息（③⁶⁷续）。

服务器（battle.passive_inject）要在战斗开始给我方角色挂被动图标
（_type==3 且 _skillScript==battle_battlestart），但 design.py 的 table()
**不含 skill 表**、服务器环境也没有 UnityPy——所以像 skill_adds /
status_cases 一样在这里离线导出所需最小字段。

输出：servers\\skill_passives.json = {"<skill_id>": {"type": <int>,
"next": <_nextLevel|0>}}（head 版判定用：链里被别的版本指向的不是头版）。

用法：uv run --offline --with UnityPy==1.25.4 python build_skill_passives.py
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
                   "skill_passives.json")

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
            if (d.get("m_Name") or "").lower() == "skill":
                rows = d.get("_rows") or []
                if rows:
                    found = (f, rows)
        if found:
            break
    if found:
        break

assert found, "skill 表没找到（webroot\\design 下）"
fname, rows = found
out = {}
for row in rows:
    if row.get("_skillScript") == "battle_battlestart":
        out[str(row["_id"])] = {"type": int(row.get("_type") or 0),
                                "next": int(row.get("_nextLevel") or 0)}
json.dump(out, open(OUT, "w", encoding="utf-8"),
          ensure_ascii=False, indent=0)
print("来自 %s：导出 %d 条 → %s" % (fname, len(out), OUT))
