# -*- coding: utf-8 -*-
"""无限之塔正常攻略追加掉落（2026-11-02 用户指定）。

规则：
  * 现有 itemdrop 池（86101…）掉落不变；
  * 1-70 层：追加该层回路（class 6/7/15）10%；
  * 71-200 层：追加「制覇者」/「真・制覇者」装備品引換補助チケ
    （item 168 / 3071）10%；
  * 自动攻略（wipeOut）与正常攻略共用同一掉落函数
    （`rewards.tower_clear_drops`），不再固定发 wipe_gift。

N1 全 200 层 normal_drop 返回正确的物品/概率
N2 强制命中：1/71/200 层分别给 300021/168/3071
N3 强制未命中：返回 0
N4 蒙特卡洛：20 层约 10%，71 层约 10%
N5 原 86101 池保持不变（仍无回路）
N6 wipe_gift 仍可作为 normal_drop 的数据源
N7 battle_reward 集成：原池 + 追加回路同时入账
N8 自动攻略与正常攻略同掉落（池 + 10% 判定，无 100% wipe_gift）
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import airship_bonus as AB  # noqa: E402
import battle as B  # noqa: E402
import endless_tower as ET  # noqa: E402
import items as IT  # noqa: E402
import rewards as R  # noqa: E402

Q = set(IT.QUARTZ_CLASSES)
FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


# ---- N1 ---------------------------------------------------------------
bad = []
for tid in range(1, 201):
    iid, rate = ET.normal_drop(tid)
    if not iid:
        bad.append((tid, "no item"))
        continue
    if tid <= 70:
        if IT.item_class(iid) not in Q or rate != ET.NORMAL_QUARTZ_RATE:
            bad.append((tid, iid, IT.item_class(iid), rate))
    elif tid <= 100:
        if iid != 168 or rate != ET.NORMAL_TICKET_RATE:
            bad.append((tid, iid, rate))
    else:
        if iid != 3071 or rate != ET.NORMAL_TICKET_RATE:
            bad.append((tid, iid, rate))
chk(not bad, "N1 200 层掉落表：%s" % (bad[:8] or "OK"))

# ---- N2/N3 ------------------------------------------------------------
_orig = ET.random.random
try:
    ET.random.random = lambda: 0.0
    chk(ET.roll_normal_drop(1) == 300021, "N2 floor1 强制命中 防御3")
    chk(ET.roll_normal_drop(71) == 168, "N2 floor71 强制命中 制覇者券")
    chk(ET.roll_normal_drop(200) == 3071, "N2 floor200 强制命中 真・制覇者券")
    ET.random.random = lambda: 0.999999
    chk(ET.roll_normal_drop(1) == 0 and ET.roll_normal_drop(71) == 0,
        "N3 强制未命中返回 0")
finally:
    ET.random.random = _orig

# ---- N4 ---------------------------------------------------------------
ET.random.seed(20261102)
N = 20000
h1 = sum(1 for _ in range(N) if ET.roll_normal_drop(1))
h71 = sum(1 for _ in range(N) if ET.roll_normal_drop(71))
r1, r71 = h1 / N, h71 / N
chk(0.095 <= r1 <= 0.105, "N4 floor1 10%%：%.2f%%" % (r1 * 100))
chk(0.095 <= r71 <= 0.105, "N4 floor71 10%%：%.2f%%" % (r71 * 100))

# ---- N5 ---------------------------------------------------------------
slots = R._slots(R.drop_row(86101), "_type", "_item", "_amount")
ids = [i for t, i, a in slots]
chk(ids == [121, 65102, 65112, 65122, 28012],
    "N5 86101 原池不变：%s" % ids)
chk(not any(IT.item_class(i) in Q for t, i, a in slots if t == 2),
    "N5 原池仍不含回路")

# ---- N6 ---------------------------------------------------------------
res = R.resolve_group(int(ET.floor_row(1).get("wipe_gift") or 0)) or {}
chk(300021 in (res.get("items") or {}),
    "N6 wipe_gift 1 层仍含 防御3（normal_drop 数据源）")


# ---- N7：battle_reward 集成：原池物品 + 追加回路同时入账 -----------------
class C:
    def __init__(self, st):
        self.state = copy.deepcopy(st)
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


_real = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "save_state.json"), encoding="utf-8"))
_orig_gb, _orig_ab = B._gb, AB.apply_battle_bonus
_orig_roll, _orig_nd = R.roll_itemdrop_into, ET.roll_normal_drop
B._gb = lambda conn, key: 0
AB.apply_battle_bonus = lambda conn, exp, sep: (exp, sep)


def _fake_roll(gid, out, depth=0):
    # 只模拟塔池 86101：固定给 121（现有掉落，证明未被改动）
    if int(gid) == 86101:
        out["items"][121] = out["items"].get(121, 0) + 1
        return (2, 121, 1)
    return _orig_roll(gid, out, depth)


try:
    R.roll_itemdrop_into = _fake_roll
    ET.roll_normal_drop = lambda tid: 300021
    c = C(_real)
    c.state["battle_mobs"] = {"roles": [800001], "lv": 1,
                              "group": 23571, "cls": 0}
    c.state["tower_battle"] = 1
    out = R.battle_reward(c)
    got = {int(k): int(v) for k, v in (out.get("items") or {}).items()}
    chk(got.get(121) == 1, "N7 原池掉落仍在：121 x%s" % got.get(121))
    chk(got.get(300021) == 1, "N7 追加回路入账：300021 x%s"
        % got.get(300021))
finally:
    R.roll_itemdrop_into = _orig_roll
    ET.roll_normal_drop = _orig_nd
    B._gb, AB.apply_battle_bonus = _orig_gb, _orig_ab

# ---- N8：自动攻略与正常攻略同掉落 ---------------------------------------
GRANTED = []
_orig_grant = R.grant_result
try:
    R.roll_itemdrop_into = _fake_roll
    ET.roll_normal_drop = lambda tid: 300021
    R.grant_result = lambda conn, res, tag="": GRANTED.append((tag, res))
    c8 = C(_real)
    row = ET.floor_row(1)
    c8.state["achievements"] = {str(a): 1 for a in row["stage_achvs"]}
    c8.state["energies"] = {str(ET.ENERGY): 5}
    ET._wipe_out(c8, 1, row)
    k = c8.pushes[-1][1]
    s32, strs = k.get("sint32"), k.get("strings")
    payload = json.loads(strs[0][0])
    got = {int(x): int(n) for x, n in payload["item"].items()}
    chk(s32[0] == [ET.C2_STAGE_START] and s32[1] == [0, 0, 1],
        "N8 自动攻略回包 4097 [0,0,1]")
    chk(got.get(121) == 1 and got.get(300021) == 1,
        "N8 自动攻略同掉落：121+300021 %s" % got)
    chk(payload["currency"] == {}, "N8 不再发 wipe_gift 米拉")
    chk(GRANTED and GRANTED[-1][1]["items"].get(121) == 1
        and GRANTED[-1][1]["items"].get(300021) == 1,
        "N8 自动攻略实际入账同正常攻略")
    # 未命中时只有原池，不再保证回路
    ET.roll_normal_drop = lambda tid: 0
    c9 = C(_real)
    c9.state["achievements"] = {str(a): 1 for a in row["stage_achvs"]}
    c9.state["energies"] = {str(ET.ENERGY): 5}
    ET._wipe_out(c9, 1, row)
    payload9 = json.loads(c9.pushes[-1][1]["strings"][0][0])
    got9 = {int(x): int(n) for x, n in payload9["item"].items()}
    chk(got9.get(121) == 1 and 300021 not in got9,
        "N8 自动攻略未命中时无回路：%s" % got9)
finally:
    R.roll_itemdrop_into = _orig_roll
    ET.roll_normal_drop = _orig_nd
    R.grant_result = _orig_grant

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
