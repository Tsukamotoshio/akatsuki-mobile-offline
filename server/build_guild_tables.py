# -*- coding: utf-8 -*-
"""导出公會设计表 → servers/guild_level.json + servers/guild_equip.json。

guild_level（106 行；group=建造 key 1-24，每 key 若干 level 行）：
    _group/_level/_lockLV/_needXP/_XP32.._XP38/_param/_nameID/_skillID
    → {group: {level: {"lockLV":…, "needXP":…, "xp": [7 个（32-38 序）],
                       "param":…, "nameID":…, "skillID":…}}}
    （"xp"[i] = sepith id 32+i 每颗的经验）

guild_build_equip（40 行；group=101-103/201-203/301-302，各 5 级）：
    _lockLV/_needXP/_itemIDs[7]/_itemExps[7]/_param/_nameID/_eqSubType
    → {group: {level: {"lockLV":…, "needXP":…, "itemIDs": […], "itemExps": […],
                       "param":…, "nameID":…, "subType":…}}}

数据用途（guild.py 捐獻 281 / 建築 288）：扣材料、算经验、按 needXP 升级。
用法：cd servers; uv run --offline --with "UnityPy==1.25.4" python build_guild_tables.py
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    _, GL = table("guild_level")
    out = {}
    for _rid, r in GL.items():
        g = int(r.get("_group") or 0)
        lv = int(r.get("_level") or 0)
        if not g or not lv:
            continue
        xp = [int(r.get("_XP%d" % (32 + i)) or 0) for i in range(7)]
        out.setdefault(str(g), {})[str(lv)] = {
            "lockLV": int(r.get("_lockLV") or 0),
            "needXP": int(r.get("_needXP") or 0),
            "xp": xp,
            "param": int(r.get("_param") or 0),
            "nameID": int(r.get("_nameID") or 0),
            "skillID": int(r.get("_skillID") or 0),
        }
    p1 = os.path.join(HERE, "guild_level.json")
    with io.open(p1, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("写", p1, "组数", len(out))

    _, GE = table("guild_build_equip")
    out2 = {}
    for _rid, r in GE.items():
        g = int(r.get("_group") or 0)
        lv = int(r.get("_level") or 0)
        if not g or not lv:
            continue
        ids = [int(x or 0) for x in (r.get("_itemIDs") or [])][:7]
        exps = [int(x or 0) for x in (r.get("_itemExps") or [])][:7]
        ids += [0] * (7 - len(ids))
        exps += [0] * (7 - len(exps))
        out2.setdefault(str(g), {})[str(lv)] = {
            "lockLV": int(r.get("_lockLV") or 0),
            "needXP": int(r.get("_needXP") or 0),
            "itemIDs": ids,
            "itemExps": exps,
            "param": int(r.get("_param") or 0),
            "nameID": int(r.get("_nameID") or 0),
            "subType": int(r.get("_eqSubType") or 0),
        }
    p2 = os.path.join(HERE, "guild_equip.json")
    with io.open(p2, "w", encoding="utf-8") as f:
        json.dump(out2, f, ensure_ascii=False, separators=(",", ":"))
    print("写", p2, "组数", len(out2))

    g1 = out.get("1", {})
    print("组1 级数:", sorted(g1, key=int), "| lv1:", g1.get("1"))
    print("组2 lv1:", (out.get("2") or {}).get("1"))
    print("装备 101 lv1:", (out2.get("101") or {}).get("1"))
    print("装备 101 lv2:", (out2.get("101") or {}).get("2"))


if __name__ == "__main__":
    main()
