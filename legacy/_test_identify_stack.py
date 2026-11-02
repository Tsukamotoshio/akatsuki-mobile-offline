# -*- coding: utf-8 -*-
"""鉴定一叠容器必须**逐个滚动**（2026-11-02 用户反馈）。

用户："鉴定逻辑有问题，怎么我刚才能鉴定3把相同的武器出来"

旧 `identify_all()` 对整叠容器只调用一次 `identify_container()`，再用
`merge_into(..., mult=amt)` 按数量放大：
  3 个「鍛冶職人の上級武器ボックス」→ 同一个随机武器 ×3。
随机池必须每个箱子各滚一次；固定清单型池重复滚结果相同，语义不变。

S1 猴补丁：一叠 3 个容器 → identify_container 必须被调用 3 次，
   三个不同结果都进合计（旧实现只调用 1 次 → FAIL）
S2 固定内容：每次返回同样的 2 个物品，一叠 3 个 → 合计 ×6（语义不变）
S3 真实 322 武器箱：一叠 20 个，鉴定结果不能全部是同一把（旧实现必全同）
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rewards as RW  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(amount):
    return FakeConn({
        "quests": {},
        "currencies": {},
        "items": {"322": {"a": int(amount), "slot": 1, "bp": 6}},
    })


# ---- 公共：不真正发物品，只看 identify_all 的合并结果 ----------------------
_orig_grant = RW.grant_result
RW.grant_result = lambda conn, res, tag="": None

# ---- S1 一叠 3 个随机容器 → 3 次独立滚动 ---------------------------------
_orig_identify = RW.identify_container
calls = []


def fake_distinct(iid):
    calls.append(iid)
    n = len(calls)
    return {"currency": {}, "items": {1000 + n: 1}, "roles": {}}


RW.identify_container = fake_distinct
c = make_conn(3)
payload, lines = RW.identify_all(c)
chk(calls == [322, 322, 322], "S1 一叠 3 个容器调用 3 次（实际 %d 次）" % len(calls))
got = (payload or {}).get("identify", {}).get("item", {})
chk(got == {"1001": 1, "1002": 1, "1003": 1},
    "S1 三个独立结果都入账：%s" % got)
chk("322" not in (c.state.get("items") or {}), "S1 整叠容器已消耗")
chk(bool(lines), "S1 有鉴定日志")

# ---- S2 固定内容：重复滚结果相同，合计数量不变 ---------------------------
RW.identify_container = lambda iid: {"currency": {}, "items": {2001: 2},
                                     "roles": {}}
c = make_conn(3)
payload, lines = RW.identify_all(c)
got = (payload or {}).get("identify", {}).get("item", {})
chk(got == {"2001": 6}, "S2 固定内容一叠 3 个 → 2×3=6（实际 %s）" % got)

# ---- S3 真实 322 武器箱：20 个不能全是同一把 -----------------------------
RW.identify_container = _orig_identify
RW.grant_result = _orig_grant
random.seed(20261102)
c = make_conn(20)
payload, lines = RW.identify_all(c)
got = (payload or {}).get("identify", {}).get("item", {})
chk(len(got) >= 2,
    "S3 20 个武器箱出至少 2 种武器（实际 %d 种：%s）" % (len(got), got))
chk(sum(got.values()) == 20, "S3 总数量仍为 20（实际 %d）" % sum(got.values()))

# ---- S4 池不存在的容器：不吞掉（保留在未鉴定袋） -------------------------
_orig_identify = RW.identify_container
# 重置为真实实现（S1/S2 的猴补丁已还原过，这里再保险一次）
RW.identify_container = _orig_identify
chk(RW.identify_container(75006) is None,
    "S4 池不存在的容器 75006 返回 None（不消耗）")
c = FakeConn({
    "quests": {}, "currencies": {},
    "items": {"75006": {"a": 2, "slot": 1, "bp": 6}},
})
payload, lines = RW.identify_all(c)
chk("75006" in (c.state.get("items") or {}),
    "S4 identify_all 保留无池容器（实际 %s）" % list(c.state.get("items") or {}))
chk(payload is None, "S4 无可鉴定物品时 payload=None")


def _equip_count(out):
    total = 0
    for iid, n in (out.get("items") or {}).items():
        row = RW.item_row(iid) or {}
        if int(row.get("_class") or 0) in (12, 13):
            total += int(n)
    return total


# ---- S5 每日补给箱：四个池全部发放 ---------------------------------------
out5 = {"currency": {}, "items": {}, "roles": {}}
RW.open_giftbox_into(29101, out5)
chk(bool(out5["items"]), "S5 每日补给箱有 AP/料理物品：%s" % out5["items"])
chk(bool(out5["currency"]), "S5 每日补给箱有耀晶片：%s" % out5["currency"])
chk(bool(out5["roles"]), "S5 每日补给箱有分隊経験：%s" % out5["roles"])
_food = sum(n for iid, n in out5["items"].items()
            if iid not in (19996, 19997, 19998))
chk(_food == 2, "S5 每日补给箱料理 x2（实际 %d：%s）"
    % (_food, out5["items"]))

# ---- S6 装備支給ボックスⅠ：武器+防具+白装備×3 --------------------------
out6 = {"currency": {}, "items": {}, "roles": {}}
RW.open_giftbox_into(29116, out6)
chk(out6["items"].get(76801) == 100,
    "S6 装備支給Ⅰ 粒子 100（实际 %s）" % out6["items"].get(76801))
chk(_equip_count(out6) == 5,
    "S6 装備支給Ⅰ 装备 5 件（武器1+防具1+白装備3，实际 %d）"
    % _equip_count(out6))

# ---- S7 装備パック 29119：仍按说明只出 1 件 -----------------------------
out7 = {"currency": {}, "items": {}, "roles": {}}
RW.open_giftbox_into(29119, out7)
chk(_equip_count(out7) == 1,
    "S7 装備パック仍只出 1 件（实际 %d）" % _equip_count(out7))

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
