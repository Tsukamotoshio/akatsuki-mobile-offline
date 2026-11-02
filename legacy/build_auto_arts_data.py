# -*- coding: utf-8 -*-
"""导出自动战斗用的魔法（アーツ）数据。

产物（servers/）：
  auto_quartz_elements.json  item id -> [地水火风时空幻] 元素值
  auto_orbment_links.json    orbment id -> 各 LINE 的槽位列表
  auto_arts.json             アーツ skill id -> {need, name}

用途：玩家自动战斗时，服务器按当前装备的石英计算可发动アーツ，
不再假装所有角色都有同一套魔法。设计表只在构建时读一次，运行时不依赖
UnityPy。

运行（stageA 目录）：
  uv run --offline --with UnityPy==1.25.4 python servers/build_auto_arts_data.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

ELEMENTS = ("earth", "water", "fire", "wind", "time", "space", "mirage")
HERE = os.path.dirname(os.path.abspath(__file__))


def _text(text_id):
    tx = P.table("text")[1]
    return ((tx.get(int(text_id)) if text_id else {}) or {}).get("_text") or ""


def main():
    quartz_rows = P.table("quartz")[1]
    item_rows = P.table("item")[1]
    skill_rows = P.table("skill")[1]
    orbment_rows = P.table("orbment")[1]

    quartz = {}
    for iid, row in item_rows.items():
        q = quartz_rows.get(int(row.get("_param1") or 0))
        if not q:
            continue
        vec = [int(q.get("_" + e) or 0) for e in ELEMENTS]
        if any(vec):
            quartz[str(int(iid))] = vec

    links = {}
    for oid, row in orbment_rows.items():
        groups = []
        for raw in (row.get("_links") or []):
            try:
                groups.append([int(x) for x in str(raw).split(",")
                               if str(x).strip()])
            except (TypeError, ValueError):
                continue
        if groups:
            links[str(int(oid))] = groups

    arts = {}
    for sid, row in skill_rows.items():
        if int(row.get("_type") or 0) != 1:
            continue
        if int(row.get("_mobArt") or 0):
            continue
        need = [int(row.get("_%sNeed" % e) or 0) for e in ELEMENTS]
        if not any(need):
            continue
        arts[str(int(sid))] = {
            "need": need,
            "name": _text(row.get("_name")),
        }

    for name, data in (
            ("auto_quartz_elements.json", quartz),
            ("auto_orbment_links.json", links),
            ("auto_arts.json", arts)):
        path = os.path.join(HERE, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
        print("%s: %d" % (name, len(data)))


if __name__ == "__main__":
    main()
