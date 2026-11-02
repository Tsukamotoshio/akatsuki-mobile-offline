# -*- coding: utf-8 -*-
"""2026-10-27 用户第 2 条：BC 购买 AP 每天上限 = 800BC 那一档（第 11 次）。

买完 800BC 后 buy_ap_times=12，再买一律拒绝（65535[7]），不扣 BC；
JST 06:00 换日后重新从 50BC 档开始。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import energy as E      # noqa: E402
import handlers as H    # noqa: E402
import rpc_ids as R     # noqa: E402


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))

    def last(self, cmd):
        for p in reversed(self.pushes):
            if p[0] == R.C_SHOP and p[1] and p[1][0] and p[1][0][0] == cmd:
                return p
        return None


def conn(times):
    return FakeConn({
        "buy_ap_day": E.business_day(), "buy_ap_times": times,
        "currencies": {"1": [10000, 0]},
        "energies": {"1": 300},
    })


# C1 第 11 次 = 800BC：允许，买完 times=12
c = conn(11)
before_bc = int(c.state["currencies"]["1"][0])
before_ap = E.get(c, E.ACTION)
H.h_shop(c, [[262], []], [], [], [])
assert c.state["buy_ap_times"] == 12, c.state["buy_ap_times"]
assert int(c.state["currencies"]["1"][0]) == before_bc - 800, \
    c.state["currencies"]["1"]
assert E.get(c, E.ACTION) == min(before_ap + 100, E.get_cap(c))
assert c.last(518) is not None
p520 = c.last(520)
assert p520 and p520[1][1] == [12], p520
print("C1 OK：第11次（800BC）成功 → times=12、BC-800、AP+100")

# C2 当天第 12 次：拒绝，不扣 BC / 不加 AP
bc1 = int(c.state["currencies"]["1"][0])
ap1 = E.get(c, E.ACTION)
H.h_shop(c, [[262], []], [], [], [])
p = c.last(65535)
assert p is not None and p[1][1] == [7], p
assert int(c.state["currencies"]["1"][0]) == bc1, c.state["currencies"]["1"]
assert E.get(c, E.ACTION) == ap1
assert c.state["buy_ap_times"] == 12
print("C2 OK：当日再买被拒（65535[7]），BC/AP 不变")

# C3 264 查询也不越界（返回 12）
c.pushes.clear()
H.h_shop(c, [[264], []], [], [], [])
p = c.last(520)
assert p and p[1][1] == [12], p
print("C3 OK：264 查询回 520[12]")

# C4 跨业务日 → 回 1，可重新买 50BC
c.pushes.clear()
c.state["buy_ap_day"] = E.business_day() - 1
H.h_shop(c, [[264], []], [], [], [])
p = c.last(520)
assert p and p[1][1] == [1], p
assert c.state["buy_ap_times"] == 1
print("C4 OK：换日重置为第1档（50BC）")

print("ALL OK — BC 购买 AP 每日 11 档上限")
