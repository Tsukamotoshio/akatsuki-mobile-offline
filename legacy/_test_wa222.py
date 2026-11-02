# -*- coding: utf-8 -*-
"""wa222：战斗训练 1-30/31-40/41-50 拆分 + 大乱斗位置覆盖 + 公告页清理。

T1 无章节按普通/困难/噩梦拆成 3 个 section，41-50 = mg5081-5090
T2 战斗设置不再有「敌方实时属性」按钮
T3 training.royale_mob_group 读取 royale_slots 覆盖（缺省回退）
T4 bulletin_pages.json 只剩原版 3 页（101-107 已移除）
"""
import inspect
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "battle_cfg"))
sys.path.insert(0, HERE)
os.chdir(HERE)

import battle_tool as B  # noqa: E402
import training as T  # noqa: E402

# ---- T1 ----
d = B.Data()
train = next(gs for title, gs, kind in d.dungeons if kind == "training")
secs = {}
for g in train:
    for s in g["sections"]:
        secs[s["name"]] = s
for name, n, first, last in (
        ("无章节（普通 1-30）", 30, "trig:5001", "trig:5030"),
        ("无章节（困难 31-40）", 10, "trig:5061", "trig:5070"),
        ("无章节（噩梦 41-50）", 10, "trig:5081", "trig:5090")):
    s = secs.get(name)
    assert s, sorted(secs)
    assert len(s["floors"]) == n, (name, len(s["floors"]))
    assert s["floors"][0][1] == first, (name, s["floors"][0])
    assert s["floors"][-1][1] == last, (name, s["floors"][-1])
assert secs["无章节（噩梦 41-50）"]["floors"][0][0].startswith(
    "第41关（噩梦1）")
print("T1 OK：普通 1-30 / 困难 31-40 / 噩梦 41-50（mg5081-5090）")

# ---- T2 ----
src = inspect.getsource(B.App._build_ui)
assert "敌方实时属性" not in src
print("T2 OK：战斗设置已无「敌方实时属性」按钮")

# ---- T3 ----
T._ROYALE_SLOTS = {"6:8": 8011}
T._ROYALE_SLOTS_MTIME = None
assert T.royale_mob_group(6, 8, 8068) == 8011
assert T.royale_mob_group(6, 7, 8067) == 8067
print("T3 OK：大乱斗位置覆盖 6:8 -> 8011；缺省回退 8067")

# ---- T4 ----
with io.open(os.path.join(HERE, "bulletin_pages.json"),
             encoding="utf-8") as f:
    pages = (json.load(f) or {}).get("pages") or []
ids = sorted(int(p["id"]) for p in pages)
assert ids == [2, 4, 5], ids
assert all(not (101 <= i <= 107) for i in ids)
print("T4 OK：公告页仅原版 3 页（2/4/5），101-107 已移除")

print("ALL OK（wa222）")
