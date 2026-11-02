# -*- coding: utf-8 -*-
"""skill id → 名称（战斗日志/实时属性显示用）。

优先从客户端 design 的 skill 表导出（全部 16040 行，含 _commonAtk 8076/8131），
拿不到 UnityPy/design 时退回 exports/.../skills_all.csv。
产物：servers/skill_names.json
用法：uv run --offline --with UnityPy==1.25.4 python servers/build_skill_names.py
"""
import csv
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "exports", "20261018_skills_explore",
                   "skills_all.csv")
OUT = os.path.join(HERE, "skill_names.json")


def _from_design():
    sys.path.insert(0, HERE)
    from peek_quest import table, text_of
    _, S = table("skill")
    names = {}
    for sid, row in S.items():
        try:
            sid = int(sid)
            nm = text_of(int(row.get("_name") or 0)) or ""
        except Exception:
            continue
        if sid and nm:
            names[str(sid)] = nm.strip()
    return names


def _from_csv():
    names = {}
    with io.open(SRC, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                sid = int(row.get("id") or 0)
            except (TypeError, ValueError):
                continue
            nm = (row.get("name") or "").strip()
            if sid and nm and str(sid) not in names:
                names[str(sid)] = nm
    return names


def main():
    names = {}
    try:
        names = _from_design()
        print("design skill 表：%d 条" % len(names))
    except Exception as e:                       # noqa: BLE001
        print("design 表不可用（%s），退回 CSV" % e)
    if not names:
        names = _from_csv()
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(names, f, ensure_ascii=False, separators=(",", ":"))
    print("skill_names.json: %d -> %s" % (len(names), OUT))


if __name__ == "__main__":
    main()
