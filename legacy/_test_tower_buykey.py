# -*- coding: utf-8 -*-
"""无限之塔 BuyKey（BC 买钥匙）回归（2026-11-02）。

B1 价格表：每把 50 BC（progressive_price 行 1；后续 -1 沿用）
B2 钥匙 0 + BC 够 → 4099 [0, tower, 0]，扣 50 BC、发 1 把、次数 +1
B3 扫讨标记 → 4099 [..., 1]
B4 BC 不足 → 4099 [7, tower, ...]，不扣 BC、不发钥匙
B5 客户端多报 count：服务器只按实际缺口收费（改包不能多买）
B6 tower_buy_ap_times 在 SAVE_KEYS（跨会话保持）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import currency as CUR          # noqa: E402
import endless_tower as ET      # noqa: E402
import energy as E              # noqa: E402
import quests as Q              # noqa: E402
import rpc_ids as R             # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, keys=0, bc=1000):
        self.state = {"items": {}, "item_slot_next": 1,
                      "currencies": {"1": [int(bc), 0]},
                      "energies": {str(ET.ENERGY): int(keys)}}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def reply(c):
    ps = [p for p in c.pushes if p[0] == R.C_ENDLESS_TOWER]
    assert ps, "没有无限之塔推送"
    return ps[-1][3]


def buy(c, tower, count, wipe=0):
    ET.handle(c, None, None, [[3], [tower, count, wipe]], [[]])
    return reply(c)


# ---- B1 ---------------------------------------------------------------
assert ET.tower_ap_price(1) == 50, ET.tower_ap_price(1)
assert ET.tower_ap_price(2) == 50, ET.tower_ap_price(2)
assert ET.tower_ap_price(99) == 50, ET.tower_ap_price(99)
print("B1 OK：每把钥匙 50 BC（BuyApTimes 1/2/99）")

# ---- B2 ---------------------------------------------------------------
c = FakeConn(keys=0, bc=1000)
p = buy(c, 1, 1, 0)
assert p[0] == [4099] and p[1] == [0, 1, 0], p
assert E.get(c, ET.ENERGY) == 1, E.get(c, ET.ENERGY)
assert CUR.get(c, 1) == 950, CUR.get(c, 1)
assert int(c.state["tower_buy_ap_times"]) == 2, c.state
print("B2 OK：买 1 把 → 4099 [0,1,0]，BC 1000->950，钥匙 0->1")

# ---- B3 ---------------------------------------------------------------
c = FakeConn(keys=0, bc=1000)
p = buy(c, 1, 1, 1)
assert p[0] == [4099] and p[1] == [0, 1, 1], p
assert E.get(c, ET.ENERGY) == 1
print("B3 OK：扫讨购买 → 4099 [0,1,1]（客户端随后自动 StartStage）")

# ---- B4 ---------------------------------------------------------------
c = FakeConn(keys=0, bc=10)
p = buy(c, 1, 1, 0)
assert p[0] == [4099] and p[1] == [7, 1, 0], p
assert E.get(c, ET.ENERGY) == 0
assert CUR.get(c, 1) == 10
print("B4 OK：BC 不足 -> 4099 [7,1,0]，不扣 BC/不发钥匙")

# ---- B5 ---------------------------------------------------------------
c = FakeConn(keys=0, bc=1000)
p = buy(c, 1, 99, 0)          # 改包多报 99 把
assert p[1] == [0, 1, 0], p
assert E.get(c, ET.ENERGY) == 1, E.get(c, ET.ENERGY)
assert CUR.get(c, 1) == 950, CUR.get(c, 1)
print("B5 OK：客户端报 99 把，服务器按缺口 1 把收费")

# ---- B6 ---------------------------------------------------------------
assert "tower_buy_ap_times" in Q.SAVE_KEYS
print("B6 OK：tower_buy_ap_times 在 SAVE_KEYS")
print("ALL OK")
