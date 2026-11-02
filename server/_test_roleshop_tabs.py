# -*- coding: utf-8 -*-
"""指名召集页签（2026-10-21，用户第 14/15 条）。

用户：
  14) 「一般召集」不是所有角色（应含所有原皮+带皮肤角色），现在只有 9 页。
  15) 「衣装強化」里应是衣装强化角色（仅作素材、无法上场），对应
      [衣替強化]…の推薦状（图 2）。

实现（tools/shopfix/build_roleshop_all.py -> servers/role_shop.json）：
  * 页签0（notify bit4）＝所有可上场角色（role_advance.non_regular=0）319 名；
  * 页签1（notify bit8）＝衣装強化素材（non_regular=1 且被
    avatar_upgrade_roles 引用的 [衣替強化] role）170 个；
  * 页签2 保留原表 30 行（みっしぃ 等）；
  * 原表 11 行 notify=12 双挂 → 去掉 bit8（衣装页签只留素材）。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

with open(os.path.join(HERE, "role_shop.json"), encoding="utf-8") as f:
    SHOP = json.load(f)
with open(os.path.join(HERE, "role_advance.json"), encoding="utf-8") as f:
    ADV = (json.load(f).get("roles") or {})

rows = SHOP["rows"]
tabs = {0: [], 1: [], 2: []}
for r in rows:
    nt = int(r.get("notify") or 0)
    t = 0 if nt & 4 else (1 if nt & 8 else 2)
    tabs[t].append(r)

# ---- R1 页签人数 ---------------------------------------------------------
# 阈值只做"整页没被清空/严重截断"的下限：角色表会随 Gacha_Tool 的手动
# 增删（role_shop_custom.json）变化，不把某一时刻的精确行数写死。
assert len(tabs[0]) >= 250, len(tabs[0])
assert len(tabs[1]) >= 120, len(tabs[1])
assert len(tabs[2]) >= 20, len(tabs[2])
print("R1 OK：页签行数 一般=%d / 衣装強化=%d / 特殊=%d"
      % (len(tabs[0]), len(tabs[1]), len(tabs[2])))

# ---- R2 一般页签全是可上场角色（non_regular=0） --------------------------
bad0 = []
for r in tabs[0]:
    a = ADV.get(str(r["role"])) or {}
    if int(a.get("non_regular") or 0):
        bad0.append(r["role"])
assert not bad0, ("一般页签混入素材/非正式角色", bad0[:10])
print("R2 OK：一般页签 %d 名全为可上场角色" % len(tabs[0]))

# ---- R3 衣装強化页签全是素材角色（non_regular=1, 无 craft_group） --------
bad1 = []
for r in tabs[1]:
    a = ADV.get(str(r["role"])) or {}
    if not int(a.get("non_regular") or 0) or int(a.get("craft_group") or 0):
        bad1.append(r["role"])
assert not bad1, ("衣装強化页签含非素材角色", bad1[:10])
print("R3 OK：衣装強化页签 %d 个全为素材角色" % len(tabs[1]))

# ---- R4 具体样本：[衣替強化]制服・リーシャ 62135 在页签1，
#         普通衣装 11901 不在页签1 --------------------------------------
ids1 = {r["role"] for r in tabs[1]}
assert 62135 in ids1, "62135 应在衣装強化页签"
assert 11901 not in ids1, "普通衣装角色不应进衣装強化页签"
print("R4 OK：素材 62135∈页签1；普通衣装 11901∉页签1")

# ---- R5 id/sort 唯一 ----------------------------------------------------
ids = [int(r.get("id") or 0) for r in rows]
sorts = [int(r.get("sort") or 0) for r in rows]
assert len(ids) == len(set(ids)), "role_shop id 重复"
assert len(sorts) == len(set(sorts)), "role_shop sort 重复"
print("R5 OK：%d 行 id/sort 唯一" % len(rows))

print("ALL OK")
