# -*- coding: utf-8 -*-
"""导出 servers/skill_range.json：技能射程 + 是否自身圆心。

    { "<skill_id>": [rng, self_only], ... }

* rng      = design skill 表 `_rng`（0 = 近战/自身圆心；>0 = 射程格数）
* self_only= 1 表示 skill_target -> role_target 的 select 只有
             Self(1)|SelfDeath(2)（自身圆心技能，不应移动后释放）

用途：battle.on_player_attack 计算 203 的 move_to（移动后发动战技），
以及客户端自身圆心技能守卫的审计。数据源 = peek_quest.table。

用法（cwd = stageA/servers）：
    uv run --offline --with UnityPy==1.25.4 python build_skill_range.py
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "skill_range.json")


def main():
    _, SK = table("skill")
    _, ST = table("skill_target")
    _, RT = table("role_target")
    out = {}
    for sid, row in SK.items():
        try:
            sid_i = int(sid)
        except (TypeError, ValueError):
            continue
        rng = float(row.get("_rng") or 0)
        tid = int(row.get("_skillTarget") or 0)
        trow = ST.get(tid) or ST.get(str(tid)) or {}
        sel_id = int(trow.get("_select") or 0)
        sel = RT.get(sel_id) or RT.get(str(sel_id)) or {}
        flags = [int(bool(x)) for x in (sel.get("_flags") or [])]
        self_only = 1 if flags and flags[0] and flags[1] \
            and not any(flags[2:]) else 0
        # SkillTarget 位（反编译 88647）：
        #   1 Self / 2 SelfDeath / 4 SelfTeam / 8 SelfTeamDeaths /
        #   16 SelfTeamSubstitute / 32 SelfTeamDeathSubstitute /
        #   64 EnemyTeam / 128 EnemyTeamSubstitute / 256 DungeonPlayer /
        #   512 EnemyTeamDeaths / 1024 EnemyTeamDeathSubstitute
        bits = 0
        for i, f in enumerate(flags):
            if f:
                bits |= 1 << i
        ally = bits & (1 | 2 | 4 | 8 | 16 | 32 | 256)
        enemy = bits & (64 | 128 | 512 | 1024)
        # 0=Map（无单位目标，矩阵按技能效果自行选边）
        # 1=自身/我方  2=敌方  3=两边都有
        kind = 0 if not (ally or enemy) else (
            3 if (ally and enemy) else (1 if ally else 2))
        # 2026-10-24：第 4 位 = design `_plusRoleRng`（1=射程再加角色 RNG）。
        # 客户端 DesignSkillRow.PlusRoleRng 参与射程计算；旧表只导出 _rng，
        # 导致同一 RNG 的角色实际射程不同/偏短（用户第 4 条实报）。
        plus = int(row.get("_plusRoleRng") or 0)
        out[str(sid_i)] = [rng, self_only, kind, plus]
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("skill_range.json：%d 行 -> %s（%.1f KB）"
          % (len(out), OUT, os.path.getsize(OUT) / 1024.0))


if __name__ == "__main__":
    main()
