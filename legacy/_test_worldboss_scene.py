# -*- coding: utf-8 -*-
"""wa245：世界BOSS战斗背景（含测试战斗）回归。

用户指定：
  月=b08 / 火=b10 / 水=b09 / 木=b11 / 金=b12 / 土=b13 / 日=b14
battle_scene 行 id：18/20/19/21/22/23/24（行号≠bNN 数字）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import battle as B          # noqa: E402
import challenge as C       # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa245"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# S1 常量与顺序
assert C.WORLD_BOSS_SCENES == (18, 20, 19, 21, 22, 23, 24), \
    C.WORLD_BOSS_SCENES
assert [C.boss_scene(i) for i in range(7)] == [18, 20, 19, 21, 22, 23, 24]
print("S1 曜日→背景行：月18(b08) 火20(b10) 水19(b09) 木21(b11) "
      "金22(b12) 土23(b13) 日24(b14) OK")

# S2 role → 背景
for i, row in enumerate(C.WEEKDAY_BOSSES):
    assert C.scene_for_role(row[0]) == C.WORLD_BOSS_SCENES[i], (
        row[0], C.scene_for_role(row[0]))
assert C.scene_for_role(123456789) in C.WORLD_BOSS_SCENES
print("S2 七只 BOSS role → 对应背景 OK")

# S3 实际挑战 _start_battle 的 spec.scene = 本日背景
cap = {}
old_run = B.run_auto_battle


def _fake_run(conn, spec):
    cap["spec"] = spec


B.run_auto_battle = _fake_run
try:
    c = FakeConn({})
    C._start_battle(c)
    assert "spec" in cap, "未调用 run_auto_battle"
    want = C.boss_scene(C._game_weekday())
    assert int(cap["spec"].get("scene") or 0) == want, (
        cap["spec"].get("scene"), want)
    print("S3 世界BOSS 实战 spec.scene=%s（本日曜日）OK" % want)
finally:
    B.run_auto_battle = old_run

print("ALL OK（wa245 世界BOSS背景）")
