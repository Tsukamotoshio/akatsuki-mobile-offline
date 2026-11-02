# -*- coding: utf-8 -*-
"""指名召集/抽卡页清理回归（2026-10-20 → 2026-10-21 改）。

历史：③⁷⁹f 曾按终版残留数据重建アリアンロード二段池（box 9001/9002）。
2026-10-20 用户明确要求把故事/活动页底部两个 FES支援 池
（「チケットを集めよう！」「アリアンロード登場」）删掉：
  * tools/shopfix/remove_aria_gacha.py 删 design_2 叠加里的
    gacha_box 9001/9002 + 相关 gacha/gacha_method 引用；
  * servers/build_gacha_boxes.py 的 REMOVED_BOX_IDS={9001,9002} 让
    cmd6 有效盒列表不再包含它们。

覆盖（从"存在"改为"已移除"回归）：
  A1 有效盒列表不含 9001/9002
  A2 费用查询/附赠票券查询对 9001/9002 返回 None（不会再被打开）
  A3 design_2 叠加无 gacha_box 9001/9002 残留
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---- A1 有效盒 -------------------------------------------------------------
c = FakeConn({"quests": {}})
ids = H._valid_gacha_box_ids(c)
assert 9001 not in ids and 9002 not in ids, ids[-10:]
print("A1 OK：有效盒不含 9001/9002（共 %d 个）" % len(ids))

# ---- A2 费用/票券 ----------------------------------------------------------
assert H._gacha_cost(9001, 1, 1) is None
assert H._gacha_cost(9002, 1, 1) is None
assert H._gacha_ticket_bonus(9001) is None
assert H._gacha_ticket_bonus(9002) is None
print("A2 OK：9001/9002 费用与附赠票券已失效")

# ---- A3 design_2 叠加无残留 -------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
try:
    import unitypy_fix  # noqa: F401
    import UnityPy
except ImportError:
    # _run_tests.py 默认环境没装 UnityPy（只有 --with 的调用才有）；
    # A1/A2 已覆盖服务器侧行为，A3 在设计表校验环境里跳过。
    print("A3 SKIP：当前环境无 UnityPy（A1/A2 已通过）")
    print()
    print("ALL OK")
    sys.exit(0)

for label, root in (("webroot_fix", "webroot_fix"),
                    ("webroot_cn", "webroot_cn")):
    p = os.path.join(ROOT, root, "design", "design_2.unity3d")
    env = UnityPy.load(p)
    rows = []
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if (d.get("m_Name") or "").lower() == "gacha_box":
            rows = d.get("_rows") or []
            break
    ids2 = {int(r.get("_id") or 0) for r in rows}
    assert 9001 not in ids2 and 9002 not in ids2, (label, sorted(ids2)[-10:])
    print("A3 OK：%s gacha_box 无 9001/9002（共 %d 行）" % (label, len(rows)))

print()
print("ALL OK")
