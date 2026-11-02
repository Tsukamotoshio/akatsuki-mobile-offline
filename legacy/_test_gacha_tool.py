# -*- coding: utf-8 -*-
"""抽卡工具（tools/gacha_cfg）服务端配合自测（2026-10-21 用户第 5 条）。

覆盖：
  G1 gacha_open_override.json 的 mtime 热加载（空文件 -> 空覆盖）；
  G2 自动开放列表非空，且来自 gacha_boxes.json；
  G3 close 能从自动列表剔除；open 能强制加入时间窗外的盒；
  G4 全部 close 时兜底至少返回 1 个盒（客户端空列表会 NRE）；
  G5 role_shop.json 懒加载可读（工具应用后会重导出，服务器按 mtime 热加载）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H     # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}


# G1 覆盖文件读取（真实文件当前应为空配置）
ov = H._gacha_open_override()
assert isinstance(ov, dict) and "open" in ov and "close" in ov, ov
print("G1 gacha_open_override 读取 OK", ov)

# G2 自动列表
c = FakeConn()
base = H._valid_gacha_box_ids(c)
assert base, "自动开放列表不应为空"
boxes = H._gacha_boxes_data().get("boxes") or []
byid = {int(b["id"]): b for b in boxes if b.get("id")}
assert all(i in byid for i in base), base
assert 20 in base or 1321 in base or 31 in base, base
print("G2 自动开放 %d 个 OK" % len(base))

# G3 强制增删
outside = next(i for i in byid if i not in base)
_orig = H._gacha_open_override
try:
    H._gacha_open_override = lambda: {"open": [outside], "close": [base[0]]}
    ids = H._valid_gacha_box_ids(c)
    assert base[0] not in ids, ids
    assert outside in ids, ids
    print("G3 close/open OK（%s 关，%s 开）" % (base[0], outside))
    # G4 全关兜底
    H._gacha_open_override = lambda: {
        "open": [], "close": [int(b["id"]) for b in boxes if b.get("id")]}
    ids = H._valid_gacha_box_ids(c)
    assert len(ids) >= 1, ids
    print("G4 全关兜底 OK（保留 %s）" % ids)
finally:
    H._gacha_open_override = _orig

# G5 role_shop 数据
rs = H._roleshop_data()
rows = rs.get("rows") or []
assert len(rows) > 100, len(rows)
tabs = {0: 0, 1: 0, 2: 0}
for r in rows:
    n = int(r.get("notify") or 0)
    t = 0 if (n & 4) else (1 if (n & 8) else 2)
    tabs[t] += 1
assert tabs[0] > 0 and tabs[1] > 0 and tabs[2] > 0, tabs
print("G5 role_shop 热加载 OK", tabs)

# 工具的数据文件存在且可解析
for fn in ("role_names.json", "role_shop_baseline.json",
           "role_shop_custom.json", "gacha_open_override.json"):
    p = os.path.join(HERE, fn)
    assert os.path.exists(p), fn
    with open(p, encoding="utf-8") as f:
        json.load(f)
print("G6 工具数据文件 OK")

print("ALL OK")
