# -*- coding: utf-8 -*-
"""自测：9520「20 大陸移動 リーベル」钩子（③⁷⁷d，2026-10-16）。

用户实报"按20的说明移动到利贝尔、未完成"：cum_move_continent 原无钩子。
现挂：h_exploration 48/96/112（客户端上报 map 100=リベル）+ design 送王都。
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H          # noqa: E402
import rpc_ids as R           # noqa: E402

n = 0


def chk(name, cond):
    global n
    n += 1
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


class FakeConn(object):
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


chk("_city_map(201)=100（王都=リベル）", H._city_map(201) == 100)
chk("_city_map(101)=101（クロスベル）", H._city_map(101) == 101)

# ---- T1: UpdateLocation [96] [map=100, city=201]（他的实机场景）→ 9520 授予 ----
c = FakeConn()
H.h_exploration(c, [[96], [100, 201]], [], [], [])
chk("T1 计数 = 1",
    int(c.state.get("achv_cum", {}).get("cum_move_continent") or 0) == 1)
chk("T1 9520 已授予", "9520" in (c.state.get("achievements") or {}))

# ---- T2: SwitchCity(48) 王都（_city_map→100）→ 授予 ----
c = FakeConn()
H.h_exploration(c, [[48], [201]], [], [], [])
chk("T2 计数 = 1",
    int(c.state.get("achv_cum", {}).get("cum_move_continent") or 0) == 1)
chk("T2 9520 已授予", "9520" in (c.state.get("achievements") or {}))
chk("T2 回包 5 [201,100]",
    any(p[0] == R.C_EXPLORATION and p[1][0][0] == 5 and p[1][1] == [201, 100]
        for p in c.pushes))

# ---- T3: クロスベル（map 101）不动 9520 ----
c = FakeConn()
H.h_exploration(c, [[96], [101, 101]], [], [], [])
H.h_exploration(c, [[112], [101]], [], [], [])
chk("T3 クロスベル不计数",
    int(c.state.get("achv_cum", {}).get("cum_move_continent") or 0) == 0)
chk("T3 9520 未授予", "9520" not in (c.state.get("achievements") or {}))

# ---- T4: SwitchMap(112) map 100 → 授予（幂等再入不重复授予） ----
c = FakeConn()
H.h_exploration(c, [[112], [100]], [], [], [])
H.h_exploration(c, [[96], [100, 201]], [], [], [])
chk("T4 计数 ≥1",
    int(c.state.get("achv_cum", {}).get("cum_move_continent") or 0) >= 1)
chk("T4 9520 授予一次",
    "9520" in (c.state.get("achievements") or {}))

# ---- T5: design 送王都（剧情版）→ 授予 ----
import design as D  # noqa: E402
c = FakeConn()
D._send_to_grancel_airport(c)
chk("T5 送王都后 9520 已授予", "9520" in (c.state.get("achievements") or {}))
chk("T5 last_map=100", int(c.state.get("last_map") or 0) == 100)

print("ALL OK (%d) — 9520 大陸移動链路通过" % n)
