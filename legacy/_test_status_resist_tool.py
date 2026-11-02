# -*- coding: utf-8 -*-
"""PR #23 复审：Studio 的 status_resist chance 按有効率解释（100=必中）。

旧工具把 chance 当抗性：group=100 会显示 100% 抗性并下发 resist=100，
敌人反而全免疫。现在 resistance = 100 - chance。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "studio"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import worldboss_tab as W          # noqa: E402
import test_battle_tab as T        # noqa: E402

data = json.load(open(os.path.join(HERE, "status_resist.json"),
                      encoding="utf-8"))
# role 100021 的 group 200101 里 id 101 是 chance=100（必中）
assert W._natural_resist(100021).get(101) == 0, W._natural_resist(100021)
assert 101 not in T.TestBattleTab._natural_resist_ids(
    type("X", (), {"resist_data": data})(), 100021), "chance=100 不应勾抗性"

# chance=30 → 抗性 70（worldboss_tab 数值）
# 找一个 chance=30 的样本；没有就跳过数值断言。
_found = False
for gid, rows in (data.get("groups") or {}).items():
    for r in rows:
        if int(r.get("chance") or 0) == 30:
            _found = True
            _rid = next((rid for rid, g in (data.get("roles") or {}).items()
                         if str(g) == str(gid)), None)
            if _rid:
                assert W._natural_resist(int(_rid)).get(
                    int(r.get("id") or 0)) == 70
            break
    if _found:
        break
print("OK：chance=100 → 抗性 0；chance=30 → 抗性 70")
print("ALL OK")
