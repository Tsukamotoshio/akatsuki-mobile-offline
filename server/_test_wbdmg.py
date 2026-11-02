# -*- coding: utf-8 -*-
"""GM「世界BOSS进度条 +N 伤害」离线测试（2026-10-20 用户需求）。

challenge.add_progress：
  * 全服进度 total 与工会进度 guild_total 同时增加；
  * 客户端按 ×1000 显示 → 存储层加 N//1000；
  * 返回 (total, guild_total)，并推 784 让面板立即刷新。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import challenge as CH   # noqa: E402
import rpc_ids as R      # noqa: E402


class FakeConn:
    def __init__(self):
        self.state = {
            "challenge": {
                "cycle_ver": 2,
                "cycle": CH._cycle_index(),
                "total": 0,
                "guild_total": 0,
            }
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def push784(c):
    for x in reversed(c.pushes):
        if x[0] == R.C_CHALLENGE and x[1] and x[1][0] and x[1][0][0] == 784:
            return x
    return None


# ---- 1) 50 亿 → 存储层 +5,000,000（显示 ×1000 = 50 亿） -------------------
c = FakeConn()
tot, gld = CH.add_progress(c, 5000000000)
assert tot == 5000000 and gld == 5000000, (tot, gld)
p = push784(c)
assert p is not None, "add_progress 应推 784 刷新面板"
assert p[2][0][4] == 5000000, ("784 totalDamage", p[2][0])
assert p[2][0][7] == 5000000, ("784 guildTotal", p[2][0])
print("1) +50亿 → total/guild_total 各 5,000,000（显示 50 亿）OK")

# ---- 2) 再次 +50 亿：累加 -------------------------------------------------
tot, gld = CH.add_progress(c, 5000000000)
assert tot == 10000000 and gld == 10000000, (tot, gld)
print("2) 连续两次 +50亿 → 100,000,000,000（显示 1000 亿）OK")

# ---- 3) 任意数值（默认按钮固定传 50 亿；自定义向下取整到 1000） ----------
c2 = FakeConn()
tot, gld = CH.add_progress(c2, 1234567890)
assert tot == 1234567 and gld == 1234567, (tot, gld)
print("3) +1234567890 → 1,234,567 存储单位（零头丢弃）OK")

# ---- 4) 0 / 负数不加 ------------------------------------------------------
c3 = FakeConn()
tot, gld = CH.add_progress(c3, 0)
assert tot == 0 and gld == 0, (tot, gld)
tot, gld = CH.add_progress(c3, -5000000000)
assert tot == 0 and gld == 0, (tot, gld)
print("4) 0 / 负数不增加 OK")

# ---- 5) 工会与全服两条进度始终同步 ---------------------------------------
c4 = FakeConn()
c4.state["challenge"]["total"] = 111
c4.state["challenge"]["guild_total"] = 222
tot, gld = CH.add_progress(c4, 5000000000)
assert tot == 111 + 5000000 and gld == 222 + 5000000, (tot, gld)
print("5) 原有进度各自保留，各自 +50亿 OK")

print("ALL OK")
