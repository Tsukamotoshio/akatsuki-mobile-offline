# -*- coding: utf-8 -*-
"""2026-10-27 用户第 8 条：新人訓練 31（イベント探索地をクリア）9531。

事件探索地（含日版本 124-130）通关 → cum_event_dgn +1 → 授予 9531。
普通探索地（instance 25）不算。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import achv as A  # noqa: E402


class C:
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# A1 事件副本 101 → 授予 9531
c = C()
got = A.on_dungeon_clear(c, 101, 2001)
assert 9531 in got, got
assert int((c.state.get("achv_cum") or {}).get("cum_event_dgn")) == 1
assert "9531" in (c.state.get("achievements") or {}), c.state.get("achievements")
print("A1 OK：事件探索地 101/2001 → 9531（进度 100%）")

# A2 日版本 127 同样计数
c2 = C()
A.on_dungeon_clear(c2, 127, 2012)
assert int((c2.state.get("achv_cum") or {}).get("cum_event_dgn")) == 1
print("A2 OK：日版本 127/2012 也计入")

# A3 普通探索地 25/5001 不计
c3 = C()
A.on_dungeon_clear(c3, 25, 5001)
assert int((c3.state.get("achv_cum") or {}).get("cum_event_dgn") or 0) == 0
print("A3 OK：普通探索地不计入 cum_event_dgn")

# A4 老档自愈：已通关事件 section（但无 cum_event_dgn）→ 登录补 1 并授予
c4 = C()
c4.state["dgn_cleared"] = [5001, 2003, 2012]
assert A.heal_event_dgn(c4) == 1
got = A.sync_progress(c4, silent=True)
assert 9531 in got, got
assert int(c4.state["achv_cum"]["cum_event_dgn"]) == 1
print("A4 OK：老档 dgn_cleared 自愈 → cum_event_dgn=1 + 9531")

print("ALL OK — 新人訓練 31 事件探索地通关计数")
