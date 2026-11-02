# -*- coding: utf-8 -*-
"""一次性：从 design_4 的 role 表抽基础属性+成长率 → servers/role_stats.json。

供 achv._team_power（総戦力公式 RoleUtil.GetTeamScore）用：
  单体分 = floor((HP*4+STR*10+ATS*10+DEF*5+ADF*5)*SPD/200)
  （README ③²² 用户截图校准；属性 = 基础 + 成长×（等级-1），
   装备/回路/覚醒加成为下界差额，先不参与。）
字段：hp/hpr/str/strr/def/defr/ats/atsr/adf/adfr/spd/spdr。
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 仓库根目录

env = UnityPy.load(os.path.join(BASE, "webroot", "design", "design_4.unity3d"))
role_tbl = None
for o in env.objects:
    try:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if (d.get("m_Name") or "") == "role":
            role_tbl = d
    except Exception:
        pass
assert role_tbl, "role 表未找到"

FIELDS = ("_hp", "_hpr", "_str", "_strr", "_def", "_defr",
          "_ats", "_atsr", "_adf", "_adfr", "_spd", "_spdr")
out = {}
for r in role_tbl["_rows"]:
    try:
        rid = str(int(r.get("_id")))
    except (TypeError, ValueError):
        continue
    row = {}
    for k in FIELDS:
        try:
            row[k[1:]] = round(float(r.get(k) or 0), 4)
        except (TypeError, ValueError):
            row[k[1:]] = 0.0
    out[rid] = row

p = os.path.join(BASE, "servers", "role_stats.json")
json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False)
print("role_stats.json 写入 %d 行" % len(out))
print("抽查 62112:", json.dumps(out.get("62112"), ensure_ascii=False))
print("抽查 302:", json.dumps(out.get("302"), ensure_ascii=False))
