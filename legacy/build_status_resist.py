# -*- coding: utf-8 -*-
"""离线导出 status_resist.json：角色异常状态抗性组（UI/战斗共用）。

数据源（终版 design）：
  design_6.status_group：group / group_subset / group_param[0]=概率%
                          / status_context / status_case / status_id
  design_4.role：_statusResistOnView → 组 id（0 = 无）
客户端 `RoleData.SetResistStatus` 把组展开成「状态图标 + 概率」；
战斗里的实际抵抗判定由服务器做，这里把同一份组数据导出给 mock 服。

用法：uv run --offline --with UnityPy==1.25.4 python build_status_resist.py
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    _, SG = table('status_group')
    _, RO = table('role')
    raw = {}
    for r in SG.values():
        g = int(r.get('_group') or 0)
        raw.setdefault(g, []).append(r)

    def expand(g, seen, out):
        if g in seen:
            return
        seen.add(g)
        for r in raw.get(g) or []:
            sub = int(r.get('_groupSubset') or 0)
            if sub:
                expand(sub, seen, out)
            else:
                sid = int(r.get('_statusId') or 0)
                case = int(r.get('_statusCase') or 0)
                ctx = int(r.get('_statusContext') or 0)
                params = [int(x or 0) for x in (r.get('_groupParams') or [])]
                chance = params[0] if params else 0
                out.append({"id": sid, "case": case, "ctx": ctx,
                            "chance": chance})
    groups = {}
    for g in raw:
        out = []
        expand(g, set(), out)
        # 同一 status id 取最高概率
        best = {}
        for it in out:
            key = (it["id"], it["case"], it["ctx"])
            if key not in best or it["chance"] > best[key]["chance"]:
                best[key] = it
        groups[str(g)] = list(best.values())
    # 2026-10-25 用户提供的月曜BOSS(990300 / 组 200651)有効率覆盖。
    # status_resist.json 的 chance = **有効率%**（战斗侧再用 100-chance
    # 当抵抗率，见 battle._status_resist_chance）。
    ovp = os.path.join(HERE, "status_resist_overrides.json")
    if os.path.exists(ovp):
        with io.open(ovp, encoding="utf-8") as f:
            ov = json.load(f)
        _case_for = {703: 1088, 200001: 1056, 199999: 262, 200000: 0}
        for gid, mp in ((ov or {}).get("groups") or {}).items():
            rows = groups.setdefault(str(gid), [])
            by_id = {int(it["id"]): it for it in rows}
            for sid_s, ch in (mp or {}).items():
                sid = int(sid_s)
                ch = int(ch)
                if sid in by_id:
                    by_id[sid]["chance"] = ch
                else:
                    rows.append({"id": sid, "case": _case_for.get(sid, 0),
                                 "ctx": 0, "chance": ch})
        print("状态抗性覆盖", ovp)
    roles = {}
    for rid, r in RO.items():
        try:
            roles[str(int(rid))] = int(r.get('_statusResistOnView') or 0)
        except (TypeError, ValueError):
            continue
    # 测试战斗工具的勾选清单（基础异常；id 与 status_resist 组一致）
    catalog = [
        {"id": 101, "case": 1046, "label": "毒"},
        {"id": 102, "case": 1047, "label": "炎伤"},
        {"id": 103, "case": 1048, "label": "冻结"},
        {"id": 104, "case": 1024, "label": "封技"},
        {"id": 105, "case": 1025, "label": "封魔"},
        {"id": 106, "case": 1043, "label": "暗闇"},
        {"id": 107, "case": 1045, "label": "睡眠"},
        {"id": 108, "case": 1040, "label": "麻痹"},
        {"id": 109, "case": 1042, "label": "混乱"},
        {"id": 110, "case": 1041, "label": "石化"},
        {"id": 703, "case": 1088, "label": "挑衅"},
        {"id": 199999, "case": 262, "label": "延迟"},
        {"id": 200000, "case": 0, "label": "能力低下"},
        {"id": 200001, "case": 1056, "label": "即死"},
    ]
    out = {"groups": groups, "roles": roles, "catalog": catalog}
    p = os.path.join(HERE, "status_resist.json")
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("写", p, "groups", len(groups), "roles", len(roles))
    for rid in (62112, 100021, 100128, 15103):
        g = roles.get(str(rid))
        print("role", rid, "group", g, "entries", len(groups.get(str(g)) or []))


if __name__ == '__main__':
    main()
