# -*- coding: utf-8 -*-
"""wa243：任务 512 DataSegment 跨线程原子性（"_push_resync 并发"）自测。

回归 2026-10-25 14:21:42 客户端实锤：
  JsonSerializationException: Failed to deserialize JSON string '1'
  → PlayerQuest.HandleSyncCmd NullReference
原因：两个 threading.Timer 线程同时 `_push_resync`，各自发「片数 "1"」+
「数据」，客户端收到「头、头、数据、数据」→ 第二个 "1" 被当 QuestSyncData。

本测试用慢速假 `_data_segment`（记录 H，睡 50ms，记录 D）并发 4 个线程，
要求序列严格是 H,D,S,H,D,S…（无 H,H 相邻、无 H,S）。
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quests as Q  # noqa: E402
import handlers as H  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-6s %-50s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self):
        self.state = {}
        self.addr = "test"

    def push(self, *a, **k):
        pass


ev = []
_ov, _od, _oe = Q.visible_quests, H._data_segment, H.send_exploration_sync
Q.visible_quests = lambda conn: {}
H.send_exploration_sync = lambda conn, quests=None: ev.append("S")


def _slow_seg(conn, mod, cmd, payload):
    ev.append("H")
    time.sleep(0.05)
    ev.append("D")


H._data_segment = _slow_seg
try:
    c = C()
    ts = [threading.Thread(target=Q._push_resync, args=(c,))
          for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
finally:
    Q.visible_quests, H._data_segment, H.send_exploration_sync = _ov, _od, _oe

chk("L1 all completed", ev.count("H") == 4 and ev.count("D") == 4
    and ev.count("S") == 4, ev)
chk("L2 header->data adjacency",
    all(ev[i + 1] == "D" for i in range(len(ev)) if ev[i] == "H"), ev)
chk("L3 no double header",
    all(not (ev[i] == "H" and ev[i + 1] == "H") for i in range(len(ev) - 1)),
    ev)
chk("L4 order", ev == ["H", "D", "S"] * 4, ev)

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (L1-L4)")
