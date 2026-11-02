# -*- coding: utf-8 -*-
"""无限之塔「自动攻略」（wipeOut）回归（2026-11-02 用户第 4 条）。

W1 三星全达成 + 钥匙够 → 4097 [0,0,1] + GiftBoxResultInfo JSON，扣 1 把钥匙，
   发放 `rewards.tower_clear_drops` 的掉落（2026-11-02 起与正常攻略一致）
W2 评价未全达成 → 4097 [15]，不扣钥匙、不发奖
W3 钥匙不足 → 4097 [3, tower]，不扣钥匙、不发奖
W4 设计数据：200 层都有 wipe_gift 且能解析（normal_drop 的数据源）
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import endless_tower as ET
import energy as E
import rewards as RW

TOWER = 1
ROW = ET.floor_row(TOWER)
STARS = [int(x) for x in (ROW.get("stage_achvs") or []) if int(x)]
COST = int(ROW.get("cost") or 1)
print("tower", TOWER, "stars", STARS, "cost", COST,
      "wipe_gift", ROW.get("wipe_gift"))

GIFT = {"currency": {}, "items": {121: 1, 300021: 1}, "roles": {}}
GRANTED = []


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def replies(c):
    out = []
    for mod, u32, u64, s32, strs in c.pushes:
        if s32 and s32[0] and s32[0][0] == ET.C2_STAGE_START:
            out.append((s32[1] if len(s32) > 1 else [],
                        strs[0] if strs else []))
    return out


RW.tower_clear_drops = lambda conn, tower, detail=None: dict(GIFT)


def _grant(conn, res, tag=""):
    GRANTED.append((tag, res))


RW.grant_result = _grant

# ---- W1：正常自动攻略 -----------------------------------------------------
GRANTED.clear()
c1 = FakeConn({"achievements": {str(a): 1 for a in STARS},
               "energies": {str(ET.ENERGY): 5}})
ET._wipe_out(c1, TOWER, ROW)
r1 = replies(c1)
assert r1 and r1[-1][0] == [0, 0, 1], r1
payload = json.loads(r1[-1][1][0])
assert set(payload) == {"currency", "item", "role"}, payload
assert payload["currency"] == {}, payload
assert payload["item"] == {str(k): v for k, v in GIFT["items"].items()}, payload
assert E.get(c1, ET.ENERGY) == 5 - COST, E.get(c1, ET.ENERGY)
assert GRANTED and GRANTED[-1][1] == GIFT, GRANTED
print("W1 OK：4097 [0,0,1] + JSON，钥匙 -%d，与正常攻略同掉落" % COST)

# ---- W2：评价未全达成 -----------------------------------------------------
GRANTED.clear()
c2 = FakeConn({"achievements": {}, "energies": {str(ET.ENERGY): 5}})
ET._wipe_out(c2, TOWER, ROW)
r2 = replies(c2)
assert r2 and r2[-1][0] == [ET.ERR_CANNOT_WITHDRAW], r2
assert E.get(c2, ET.ENERGY) == 5
assert not GRANTED
print("W2 OK：评价未达成 -> 4097 [15]，不扣钥匙")

# ---- W3：钥匙不足 ---------------------------------------------------------
GRANTED.clear()
c3 = FakeConn({"achievements": {str(a): 1 for a in STARS},
               "energies": {str(ET.ENERGY): 0}})
ET._wipe_out(c3, TOWER, ROW)
r3 = replies(c3)
assert r3 and r3[-1][0] == [ET.ERR_KEY_NOT_ENOUGH, TOWER], r3
assert E.get(c3, ET.ENERGY) == 0
assert not GRANTED
print("W3 OK：钥匙不足 -> 4097 [3,%d]，不扣钥匙" % TOWER)

# ---- W4：设计数据完整性（真实 resolve_group） -----------------------------
_real_resolve = RW.resolve_group
bad = []
for tid in sorted(ET._floors(), key=lambda x: int(x)):
    row = ET.floor_row(tid)
    gid = int(row.get("wipe_gift") or 0)
    if not gid:
        bad.append((tid, "no gift"))
        continue
    res = _real_resolve(gid)
    if not res or not (res["currency"] or res["items"] or res["roles"]):
        bad.append((tid, "empty %s" % gid))
assert not bad, bad[:10]
print("W4 OK：200 层 wipe_gift 全部可解析")
print("ALL OK")
