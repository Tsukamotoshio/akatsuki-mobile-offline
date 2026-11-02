# -*- coding: utf-8 -*-
"""离线导出 element_data.json：元素克制表 + 每个 role 的元素/元素效果行。

design_2.element_effect（234 行）：
    _earthAdd/_waterAdd/_fireAdd/_windAdd/_timeAdd/_spaceAdd/_mirageAdd
    100 = 普通，>100 = 弱点，<100 = 耐性。
design_4.role：
    _element       1..7（1地 2水 3火 4风 5时 6空 7幻）
    _elementEffect 指向 element_effect._id（0 = 全 100）

用法：uv run --offline python build_element_data.py
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = ("earth", "water", "fire", "wind", "time", "space", "mirage")


def main():
    _, EE = table('element_effect')
    _, RO = table('role')
    effects = {}
    for eid, row in EE.items():
        vals = [int(row.get('_%sAdd' % k) or 100) for k in KEYS]
        effects[str(int(eid))] = vals
    roles = {}
    for rid, row in RO.items():
        roles[str(int(rid))] = {
            "element": int(row.get('_element') or 0),
            "effect": int(row.get('_elementEffect') or 0),
        }
    # 2026-10-25 用户提供的月曜BOSS数据：effect 289 的「幻」应为 150
    # （design_2.element_effect 实表写的是 100）。覆盖只改 mock 服数据，
    # 客户端情报卡通过 224 显示同一组值。
    ovp = os.path.join(HERE, "element_overrides.json")
    if os.path.exists(ovp):
        with io.open(ovp, encoding="utf-8") as f:
            ov = json.load(f)
        for k, v in (ov or {}).items():
            effects[str(int(k))] = [int(x) for x in v]
        print("元素覆盖", ovp, len(ov or {}))
    out = {"effects": effects, "roles": roles}
    p = os.path.join(HERE, "element_data.json")
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("写", p, "effects", len(effects), "roles", len(roles))
    for rid in (100286, 15103, 62112, 2505):
        print(rid, roles.get(str(rid)),
              "effect", effects.get(str(roles.get(str(rid), {}).get("effect"))))


if __name__ == '__main__':
    main()
