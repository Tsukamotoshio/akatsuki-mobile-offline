# -*- coding: utf-8 -*-
"""rewrite.py 里不依赖游戏数据的纯函数自测：队伍顺序在 PC 一套 / 手游多套之间的转换。

用法：python tools/jp_mobile/_test_rewrite.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rewrite as RW      # noqa: E402

PC = '[["role-local-201","role-local-302",null,null],[null,null,null,null]]'

# T1 PC 一套 → 手游 TEAM_SETS 套，第 1 套原样、其余为空；再转回来和原串一致
mob = RW.team_to_mobile(PC)
v = json.loads(mob)
assert len(v) == RW.TEAM_SETS, len(v)
assert v[0] == json.loads(PC) and all(RW.is_empty_team(t) for t in v[1:])
assert RW.team_to_pc(mob) == PC
print("T1 一套 ↔ 多套往返 OK")

# T2 空串原样
assert RW.team_to_mobile("") == "" and RW.team_to_pc("") == ""
print("T2 空串 OK")

# T3 已经 ≥ TEAM_SETS 套：不截断、不出错
many = json.dumps([json.loads(PC)] * (RW.TEAM_SETS + 2))
assert len(json.loads(RW.team_to_mobile(many))) == RW.TEAM_SETS + 2
print("T3 套数够多时不截断 OK")

# T4 第 2 套以后非空：取第 1 套，并给出警告
sets = [RW.EMPTY_TEAM] * RW.TEAM_SETS
sets = [json.loads(PC), sets[1], [["role-local-73", None, None, None], [None] * 4]] + sets[3:]
warns = []
assert RW.team_to_pc(json.dumps(sets), warn=warns.append) == PC
assert warns and "[3]" in warns[0], warns          # 下标 2 = 第 3 套
print("T4 其余套非空时警告 OK")

print("ALL OK")
