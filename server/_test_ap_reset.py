# -*- coding: utf-8 -*-
"""BC 购买 AP 档位每日重置（2026-10-21，用户第 13 条）。

"用 BC 购买 AP 当天按次数递增，第二天（几点算第二天？）应重置"
→ 与日替任务/レイド同一边界：JST 06:00 业务日。
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import energy as E      # noqa: E402
import handlers as H    # noqa: E402
import rpc_ids as R     # noqa: E402

JST = datetime.timezone(datetime.timedelta(hours=9))


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def epoch(y, m, d, hh, mm=0):
    return datetime.datetime(y, m, d, hh, mm, tzinfo=JST).timestamp()


# ---- B1 业务日边界：JST 06:00 换日 ---------------------------------------
d_prev = E.business_day(epoch(2026, 10, 21, 5, 59))
d_now = E.business_day(epoch(2026, 10, 21, 6, 0))
assert d_now == d_prev + 1, (d_prev, d_now)
assert E.business_day(epoch(2026, 10, 21, 0, 0)) == d_prev
print("B1 OK：JST 00:00-05:59 算前一天，06:00 换日")

# ---- B2 跨日查询 264 → 档位打回 1 ---------------------------------------
c = FakeConn({"buy_ap_times": 7, "buy_ap_day": d_prev - 1})
H.h_shop(c, [[264], []], [], [], [])
p = [x for x in c.pushes if x[0] == R.C_SHOP and x[1] and x[1][0] == [520]]
assert p and p[-1][1][1] == [1], p
assert c.state["buy_ap_times"] == 1
print("B2 OK：跨业务日首次查询 → 520[1]（档位重置）")

# ---- B3 同日再查 → 保留当天档位（用运行时的当前业务日） ------------------
c = FakeConn({"buy_ap_times": 4, "buy_ap_day": E.business_day()})
H.h_shop(c, [[264], []], [], [], [])
p = [x for x in c.pushes if x[0] == R.C_SHOP and x[1] and x[1][0] == [520]]
assert p and p[-1][1][1] == [4], p
assert c.state["buy_ap_times"] == 4
print("B3 OK：同一业务日保留当天已买档位（520[4]）")

# ---- B4 老存档（无 buy_ap_day，times 已累加）→ 首次访问重置 -------------
c = FakeConn({"buy_ap_times": 9})
H.h_shop(c, [[264], []], [], [], [])
p = [x for x in c.pushes if x[0] == R.C_SHOP and x[1] and x[1][0] == [520]]
assert p and p[-1][1][1] == [1], p
print("B4 OK：旧档无日期记录 → 视为跨日重置")

print("ALL OK")
