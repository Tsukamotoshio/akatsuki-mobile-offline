# -*- coding: utf-8 -*-
"""回退到 リィシャ（62105）覚醒之前（2026-10-12 晚，停服跑）。

逆向 15:18 之后用户的所有测试动作（日志逐条实锤）：
  #1 15:18:06 覚醒 62105→62106（耗 55#40/#39/#38/#35 + 75 base，米拉 -650000）
  #A 15:36:31 训练 62005（耗 66#25-28，米拉 -200000）
  #B 15:36:57 兑换 role75×4（耗 1123×80）
  #C 15:37:07 覚醒 62005→62006（耗 55#34/#33/#42/#36 + 75#45，米拉 -650000）
  #E 15:56:20 训练 4405（耗 66#9/#8/#32/#4，米拉 -200000）
  #F 15:56:49 覚醒 4405→4406（耗 55#41/#37/55本体 + 75#44/#43，米拉 -650000）
目标状态 = 刚好「15:17:50 兑换 role75（1123×20）之后、15:18:06 覚醒之前」：
  62105 在（Lv30/xp225556，导力器上是 90501+300001+308006），55 本体+10 个複製体，
  66 的 29 个複製体，75 本体（无複製体），1123×80，米拉 4,950,000。
保留/返还：1123 +80、米拉 +2,350,000、全部素材 uids 原样放回（serial 单调不重用）。
注意：成就/通知不回收（测试痕迹，不影响重测）。
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")

d = json.load(io.open(SAVE, encoding="utf-8"))
owned = [int(x) for x in d["roles_owned"]]

# --- 觉醒逆变换：角色本体换回 + uid 覆写清除 ---
for old, new in ((62105, 62106), (62005, 62006), (4405, 4406)):
    assert new in owned, ("%s 应在 roles_owned（现状态不符）" % new, owned)
    owned[owned.index(new)] = old
    d.get("role_uid_override", {}).pop(str(new), None)
d["roles_owned"] = owned
assert 62105 in owned and 62005 in owned and 4405 in owned
assert not (d.get("role_uid_override") or {}), d.get("role_uid_override")

# --- 複製体还原（uids 逐条对照日志）---
dupes = d.setdefault("role_dupes", {})
d66 = list(dupes.get("66") or [])
for u in ("role-local-66#4", "role-local-66#8", "role-local-66#9",
          "role-local-66#25", "role-local-66#26", "role-local-66#27",
          "role-local-66#28", "role-local-66#32"):
    assert u not in d66, (u, d66)
    d66.append(u)
d66.sort(key=lambda s: int(s.rsplit("#", 1)[-1]))
dupes["66"] = d66
assert len(d66) == 29, d66
d55 = ["role-local-55#%d" % i for i in range(33, 43)]   # #33..#42（10 只）
assert not (dupes.get("55") or []), dupes.get("55")
dupes["55"] = d55
assert 55 in owned or True
assert "role-local-55" not in (dupes.get("55") or [])
dupes["75"] = []          # 75 只留本体（15:17:50 兑换的那只）

# --- 等级账：62105 回满级状态；62005/4405 回默认 ---
lv = d.setdefault("role_lv", {})
lv["62105"] = {"lv": 30, "xp": 225556}    # 覚醒前的原值（15:05 实读）
lv.pop("62005", None)
lv.pop("4405", None)
lv.pop("62106", None)
lv.pop("62006", None)
lv.pop("4406", None)

# --- 编队：回 15:18 之前的阵容（#1 变换 + #D 保存一并撤销）---
d["deploy"] = [62105, 302, 5903, 201]
d["team_sub"] = [1304]

# --- 米拉 / 1123 返还 ---
cur = d.setdefault("currencies", {})
mira = int((cur.get("16") or [0])[0])
cur["16"] = [mira + 2350000, 0]           # 650k*3 + 200k*2
it = d.setdefault("items", {})
rec = it.get("1123")
if rec:
    rec["a"] = int(rec.get("a") or 0) + 80
else:
    it["1123"] = {"a": 80, "slot": int(d.get("item_slot_next") or 9001),
                  "bp": 9}
    d["item_slot_next"] = int(d.get("item_slot_next") or 9001) + 1

io.open(SAVE, "w", encoding="utf-8").write(
    json.dumps(d, ensure_ascii=False, separators=(",", ":")))

d2 = json.load(io.open(SAVE, encoding="utf-8"))
print("回退完成：")
print("  roles_owned 尾部:", d2["roles_owned"][-8:])
print("  role_uid_override:", d2.get("role_uid_override"))
print("  role_dupes:", {k: len(v) for k, v in d2["role_dupes"].items()})
print("  role_lv[62105]:", d2["role_lv"].get("62105"))
print("  deploy:", d2["deploy"], "team_sub:", d2["team_sub"])
print("  mira:", d2["currencies"]["16"], "1123:", d2["items"].get("1123"))
print("  orbments keys:", list((d2.get("orbments") or {}).keys()))
