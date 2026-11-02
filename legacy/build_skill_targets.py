# -*- coding: utf-8 -*-
"""离线导出 servers/skill_targets.json —— 技能的目标侧 / 范围（2026-10-25）。

数据源：design skill._skillTarget → skill_target 行
        （_select/_cast → role_target._flags 位掩码，_area，_s_maps）。

客户端 `SkillTarget` 位掩码（Game.Battle.Skill.SkillTarget）：
    Self=1 / SelfDeath=2 / SelfTeam=4 / SelfTeamDeaths=8 /
    SelfTeamSubstitute=16 / SelfTeamDeathSubstitute=32 /
    EnemyTeam=64 / EnemyTeamSubstitute=128 / DungeonPlayer=256 /
    EnemyTeamDeaths=512 / EnemyTeamDeathSubstitute=1024
`role_target` 行的 `_flags[0..8]` 每一位 = 上述 1<<i。

`EnArea`：0=FullMap 1=Single 2=Circle0 3=Circle1 … 8=Circle6
          9..16=Rectangle1..8。

输出：{"<skillId>": [selectFlags, castFlags, area, sMaps, roleGroup], …}
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table

HERE = os.path.dirname(os.path.abspath(__file__))


def _flags(row):
    v = 0
    for i, b in enumerate(row.get("_flags") or []):
        if b:
            v |= 1 << i
    return v


def main():
    _, SK = table("skill")
    _, ST = table("skill_target")
    _, RT = table("role_target")
    rt = {int(k): _flags(v) for k, v in RT.items()}

    def row_of(tid):
        tid = int(tid or 0)
        return ST.get(tid) or ST.get(str(tid)) or {}

    out = {}
    for sid, s in SK.items():
        try:
            i = int(sid)
        except (TypeError, ValueError):
            continue
        tr = row_of(s.get("_skillTarget"))
        if not tr:
            continue
        sel = rt.get(int(tr.get("_select") or 0), 0)
        cast = rt.get(int(tr.get("_cast") or 0), 0)
        out[str(i)] = [int(sel), int(cast), int(tr.get("_area") or 0),
                       1 if tr.get("_sMaps") else 0,
                       int(tr.get("_role_group") or 0)]

    p = os.path.join(HERE, "skill_targets.json")
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("写", p, "skills", len(out))
    for sid in (360, 121, 122, 140, 142, 160, 163, 201, 301, 321, 143,
                24604, 24623):
        print(sid, out.get(str(sid)))


if __name__ == "__main__":
    main()
