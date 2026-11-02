# -*- coding: utf-8 -*-
"""自测：七曜セピス回廊 二层跑法（SEPITH_RUNS，2026-10-16）。

用户口径："这个副本只有1层普通层+1层BOSS层" → 与ミラ同构的
[5 图池随机抽 1 → BOSS 单间层]；覆盖全 7 元素 × 初/中/上/究 = 28 section；
抽签重载沿用、跨池旧抽签重抽。
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dungeon as D          # noqa: E402


class FakeConn(object):
    def __init__(self):
        self.state = {}


n = 0


def chk(name, cond):
    global n
    n += 1
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


ALL = sorted(D.SEPITH_RUNS.keys())
chk("28 个 section（7 元素 × 4 难度）",
    ALL == list(range(2001, 2022)) + list(range(2022, 2029)))

for sec, (fam, boss) in sorted(D.SEPITH_RUNS.items()):
    c = FakeConn()
    c.state["dungeon_section"] = sec
    fl = D.floors_of(c)
    chk("sec %s: 二层" % sec, len(fl) == 2)
    chk("sec %s: 第一层 ∈ 池 %s" % (sec, fam),
        fl[0] in ["%d_%05d" % (fam, i) for i in range(1, 6)])
    chk("sec %s: 第二层 = BOSS %s" % (sec, boss), fl[1] == boss)

# 抽签沿用（同一次访问/重载不重抽）
c = FakeConn()
c.state["dungeon_section"] = 2003
chk("重载沿用同一张池图", D.floors_of(c) == D.floors_of(c))

# 旧抽签属于别的池（ミラ池）→ 重抽
c = FakeConn()
c.state["dungeon_section"] = 2003
c.state["dungeon_floor_name"] = "32001_00002"
fl = D.floors_of(c)
chk("跨池旧抽签重抽", fl[0].startswith("32009_") and fl[1] == "32010_00000")

# 元素映射抽查
chk("2004(水) -> 32011/32012", D.SEPITH_RUNS[2004] == (32011, "32012_00000"))
chk("2022(地初級) -> 32009/32010", D.SEPITH_RUNS[2022] == (32009, "32010_00000"))
chk("2028(幻初級) -> 32021/32022", D.SEPITH_RUNS[2028] == (32021, "32022_00000"))

print("ALL OK (%d)" % n)
