# -*- coding: utf-8 -*-
"""世界BOSS 今日最高记录按天重置（JST 06:00）自测。"""
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
import challenge as CH


class FakeConn:
    def __init__(self):
        self.state = {}


# D1 全部清零：跨日
c = FakeConn()
st = c.state.setdefault("challenge", {})
st["best"] = 123456
st["best_cycle"] = CH._cycle_index() - 1
st["total"] = 999
CH._sync_best_day(st)
assert st["best"] == 0, st
assert st["best_cycle"] == CH._cycle_index(), st
print("D1 OK：跨日 best 清零（total 不动）")

# D2 同一天不清零
st["best"] = 777
CH._sync_best_day(st)
assert st["best"] == 777, st
print("D2 OK：同一天保留今日最高")

# D3 _tick 跨日也会清零（原有路径）
c = FakeConn()
st = c.state.setdefault("challenge", {})
st["cycle"] = CH._cycle_index() - 1
st["cycle_ver"] = 2
st["best"] = 555
st["total"] = 10
CH._tick(c)
assert st["best"] == 0 and st["total"] == 0, st
assert st["best_cycle"] == CH._cycle_index(), st
print("D3 OK：_tick 跨日清零 total/best + best_cycle 同步")

print("ALL OK — 世界BOSS 今日最高记录按天重置")
