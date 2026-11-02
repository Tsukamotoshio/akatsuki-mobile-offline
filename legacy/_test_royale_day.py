# -*- coding: utf-8 -*-
"""大乱闘换日边界（2026-10-21，用户第 3 条）。

用户："大乱斗过0点会判定到第二天，6点好像又会再判定一次，检查。"
原版：每日 06:00 JST 业务日换日（与每日次数复位一致）。
旧实现 _royale_open 直接取日历 weekday → 00:00 换一次、06:00 复位后
又按新星期算一次。修法：JST now - 6h 再取 weekday。
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import training as T  # noqa: E402

JST = datetime.timezone(datetime.timedelta(hours=9))


def dt(y, m, d, hh, mm=0):
    return datetime.datetime(y, m, d, hh, mm, tzinfo=JST)


# ---- D1: 周三 00:30 / 05:59 仍算周二（前一业务日） ------------------------
# 2026-10-20 = 周二(1)；2026-10-21 = 周三(2)
assert T._royale_dow_at(dt(2026, 10, 20, 23, 59)) == 1
assert T._royale_dow_at(dt(2026, 10, 21, 0, 0)) == 1, "00:00 不应换日"
assert T._royale_dow_at(dt(2026, 10, 21, 0, 30)) == 1
assert T._royale_dow_at(dt(2026, 10, 21, 5, 59)) == 1
print("D1 OK：JST 00:00/00:30/05:59 仍属于前一业务日（周二）")

# ---- D2: 06:00 整点换日 → 周三 ------------------------------------------
assert T._royale_dow_at(dt(2026, 10, 21, 6, 0)) == 2, "06:00 应换日"
assert T._royale_dow_at(dt(2026, 10, 21, 12, 0)) == 2
print("D2 OK：JST 06:00 起才算周三")

# ---- D3: 章节开放跟着业务日走（周三 00:30 → 周二章节 = 第6章 火） --------
_orig = T._royale_today
try:
    T._royale_today = lambda: T._royale_dow_at(dt(2026, 10, 21, 0, 30))
    row6 = {"_book": 2, "_chapter": 6}   # 火曜
    row1 = {"_book": 2, "_chapter": 1}   # 木曜
    row4 = {"_book": 2, "_chapter": 4}   # 日曜
    assert T._royale_open(row6), "周三 00:30 应仍是周二=第6章开放"
    assert not T._royale_open(row1)
    assert not T._royale_open(row4)
    T._royale_today = lambda: T._royale_dow_at(dt(2026, 10, 21, 6, 0))
    assert not T._royale_open(row6), "06:00 后换周三=休（无章节）"
    assert not T._royale_open(row1)
    assert not T._royale_open(row4)
finally:
    T._royale_today = _orig
print("D3 OK：开放章节在 00:00 不变、06:00 才换（周三无章节）")

# ---- D4: 章节→星期映射保持（木金土日月火） ------------------------------
assert T._ROYALE_CHAPTER_DOW == {1: 3, 2: 4, 3: 5, 4: 6, 5: 0, 6: 1}
print("D4 OK：1-6 章 = 木金土日月火，周三休")

print("ALL OK")
