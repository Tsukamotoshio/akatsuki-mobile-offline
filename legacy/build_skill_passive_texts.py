# -*- coding: utf-8 -*-
"""导出被动/指挥技能的说明文本（note1/note2）→ skill_passive_texts.json。

数据源：design skill 表的 `_note1`/`_note2` 文本 id + text_full.json。
只导出 skill_passives.json 里 type 3(Passive)/4(Aura/Command) 的技能。

用法（cwd = stageA/servers）：
    uv run --offline --with UnityPy==1.25.4 python build_skill_passive_texts.py
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from peek_quest import table  # noqa: E402

OUT = os.path.join(HERE, "skill_passive_texts.json")


def main():
    sp = json.load(io.open(os.path.join(HERE, "skill_passives.json"),
                           encoding="utf-8"))
    txt = json.load(io.open(os.path.join(HERE, "text_full.json"),
                            encoding="utf-8"))
    _, SK = table("skill")
    out = {}
    for sid_s, meta in sp.items():
        if int(meta.get("type") or 0) not in (3, 4):
            continue
        try:
            sid = int(sid_s)
        except (TypeError, ValueError):
            continue
        row = SK.get(sid) or SK.get(str(sid)) or {}
        if not row:
            continue
        t1 = txt.get(str(row.get("_note1"))) if row.get("_note1") else ""
        t2 = txt.get(str(row.get("_note2"))) if row.get("_note2") else ""
        out[str(sid)] = {
            "type": int(meta.get("type") or 0),
            "note1": t1 or "",
            "note2": t2 or "",
        }
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("skill_passive_texts.json：%d 条 -> %s（%.1f KB）"
          % (len(out), OUT, os.path.getsize(OUT) / 1024.0))


if __name__ == "__main__":
    main()
