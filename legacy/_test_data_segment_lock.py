# -*- coding: utf-8 -*-
"""PR #23 复审：_data_segment 的“片数头 + 数据片”必须按连接串行。

两个线程同时推不同 cmd 的分段；锁生效时每个分段内部连续，不会出现
A 的头、B 的头、A 的数据、B 的数据。
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import handlers as H  # noqa: E402


class C:
    def __init__(self):
        self.seq = []
        self.lock = threading.Lock()

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        cmd = int((uint32 or [[0]])[0][0])
        s = (strings or [[""]])[0][0]
        with self.lock:
            self.seq.append((cmd, s))
        time.sleep(0.001)


c = C()
bar = threading.Barrier(2)


def run(cmd, ch):
    bar.wait()
    H._data_segment(c, 999, cmd, ch * 120000)


t1 = threading.Thread(target=run, args=(1, "A"))
t2 = threading.Thread(target=run, args=(2, "B"))
t1.start()
t2.start()
t1.join()
t2.join()

# 每个 cmd 的序列必须是：头(数字) + 若干同字符数据片，且中间不夹别的 cmd。
for cmd, ch in ((1, "A"), (2, "B")):
    rows = [s for cc, s in c.seq if cc == cmd]
    assert rows and rows[0].isdigit(), (cmd, rows[:3])
    n = int(rows[0])
    assert len(rows) == n + 1, (cmd, n, len(rows))
    assert all(r and set(r) == {ch} for r in rows[1:]), (cmd, rows[1:3])
    # 在总序列里，这一段必须连续
    idx = [i for i, (cc, _s) in enumerate(c.seq) if cc == cmd]
    assert idx == list(range(idx[0], idx[0] + len(idx))), (cmd, idx)

print("OK：两路 DataSegment 各自连续（头 + 数据片不交织）")
print("ALL OK")
