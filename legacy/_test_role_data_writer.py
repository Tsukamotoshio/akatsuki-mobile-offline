# -*- coding: utf-8 -*-
"""wa236：计算器永久写入器的数值逻辑（W1-W8）。

只测纯计算函数，不写任何文件；UnityPy 用假模块顶掉，
这样 `uv run python`（无 UnityPy 的环境）也能跑。
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "studio"))

# role_data_writer 顶层 import UnityPy；测试不跑 UnityPy 分支
sys.modules.setdefault("unitypy_fix", types.ModuleType("unitypy_fix"))
_fake = types.ModuleType("UnityPy")
_fake.load = lambda *a, **k: None
sys.modules.setdefault("UnityPy", _fake)

import role_data_writer as W  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-46s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


# W1 等级链：按当前等级属性同比例缩放 base/grow（HP 含 ×25 成长）
row = {"_id": 1, "_levelGroup": 136, "_rarity": 6, "_ep": 10,
       "_hp": 100.0, "_hpr": 10.0,
       "_str": 50.0, "_strr": 5.0, "_def": 40.0, "_defr": 4.0,
       "_ats": 30.0, "_atsr": 3.0, "_adf": 28.0, "_adfr": 2.0,
       "_spd": 12.0, "_spdr": 1.0, "_dex": 9.0, "_dexr": 0.5,
       "_agl": 8.0, "_aglr": 0.5, "_mov": 5, "_rng": 1}
attrs = {"levels": {"136": 1}}
# lv11 的裸值：HP=100+10*10*25=2600、STR=50+10*5=100
r, lvmin, changed = W._scale_role(
    [row], 1, 11, {"hp": 5200, "str": 150, "ep": 30}, attrs, [])
chk("W1 lvmin", lvmin == 1)
chk("W1 HP x2", abs(r["_hp"] - 200.0) < 1e-6
    and abs(r["_hpr"] - 20.0) < 1e-6, (r["_hp"], r["_hpr"]))
chk("W1 STR x1.5", abs(r["_str"] - 75.0) < 1e-6
    and abs(r["_strr"] - 7.5) < 1e-6, (r["_str"], r["_strr"]))
chk("W1 EP", r["_ep"] == 30)
chk("W1 changed", len(changed) == 3, changed)

# W2 缩放后同一等级的实际值等于用户目标（误差 < 0.01%）
hp_now = W._role_val(r, "hp", 11, 1)
str_now = W._role_val(r, "str", 11, 1)
chk("W2 HP target", abs(hp_now - 5200) < 0.01, hp_now)
chk("W2 STR target", abs(str_now - 150) < 0.001, str_now)

# W3 文本只改明确写威力的数字，不碰状态概率
chk("W3 status chance", W._num_replace("確率10%で石化", 10, 20)
    == "確率10%で石化")
chk("W3 power pct", W._num_replace("威力10%アップ", 10, 20)
    == "威力20%アップ")
chk("W3 dmg pct", W._num_replace("ダメージ10％", 10, 20)
    == "ダメージ20％")
chk("W3 nopct", W._num_replace("10%の威力", 10, 20) == "20%の威力")

# W4 skill_chains 反查链：1322131 → … → 1322134
_sc, _prev = W._chains()
chain = W._chain_of(1322134, _prev)
chk("W4 chain", chain == [1322131, 1322132, 1322133, 1322134], chain)

# W5 被动属性：同一 case 的多条 add 按总量缩放
meta = {"101": {"case": 516}, "102": {"case": 516},
        "103": {"case": 678}, "104": {"case": 1068}}
rows = [
    [101, [0, 2, 20], 1],
    [102, [0, 2, 10], 1],
    [103, [0, 0, 5], 1],
    [104, [0, 0, 0, 50, 50, 0], 1],
]
n = W._apply_effect_edits(
    rows, meta, {"attr_pct": {"6": 60}, "crit": 10,
                 "dmg_rows": [[0, 0, 150, 150]]})
chk("W5 attr total", abs(rows[0][1][2] - 40.0) < 1e-6
    and abs(rows[1][1][2] - 20.0) < 1e-6, (rows[0][1], rows[1][1]))
chk("W5 crit", abs(rows[2][1][2] - 10.0) < 1e-6, rows[2][1])
chk("W5 dmg row", rows[3][1][3] == 150 and rows[3][1][4] == 150,
    rows[3][1])
chk("W5 count", n == 4, n)

# W6 负向 case 保持符号：539 是 -会心
meta2 = {"201": {"case": 538}, "202": {"case": 539}}
rows2 = [[201, [0, 0, 8], 1], [202, [0, 0, 2], 1]]
W._apply_effect_edits(rows2, meta2, {"crit": 12})
# 原总量 8-2=6 → ×2 → 16 / 4；符号仍是 +16 和 -4
chk("W6 signed", abs(rows2[0][1][2] - 16.0) < 1e-6
    and abs(rows2[1][1][2] - 4.0) < 1e-6, (rows2[0][1], rows2[1][1]))

# W7 1068 多行按出现顺序写入
meta3 = {"301": {"case": 1068}, "302": {"case": 1068}}
rows3 = [[301, [0, 0, 0, 50, 50, 0], 1],
         [302, [0, 0, 0, 80, 80, 0], 1]]
W._apply_effect_edits(
    rows3, meta3, {"dmg_rows": [[0, 0, 110, 110], [0, 0, 220, 220]]})
chk("W7 rows", rows3[0][1][3] == 110 and rows3[1][1][3] == 220,
    (rows3[0][1], rows3[1][1]))

# W8 没有任何匹配 case 时不动原数据
meta4 = {"401": {"case": 702}}
rows4 = [[401, [0, 0, 30], 1]]
W._apply_effect_edits(rows4, meta4, {"attr_pct": {"6": 99}})
chk("W8 untouched", rows4[0][1][2] == 30, rows4[0][1])

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (%d checks)" % 8)
