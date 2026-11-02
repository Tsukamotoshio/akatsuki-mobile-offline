# -*- coding: utf-8 -*-
"""生成综合工具 GM「角色发放」目录（wa216，用户第 3 条）。

来源 = 指名召集「一般推薦」页（role_shop 行 notify & 4），**一律取 ★6 形态**：
  * role_shop.json        角色 id
  * role_advance.json     `next` 升星链 → 追到最终形态；ranrity 必须 6
  * design role 表 _class 1=防御 / 2=攻击 / 3=支援（客户端 ClassType）
  * role_names.json       名字（取最终形态）
输出 servers/gm_role_catalog.json：
  [{role, name, cls, rarity}, ...]（按 cls, name 排序）
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(n):
    with io.open(os.path.join(HERE, n), encoding="utf-8") as f:
        return json.load(f)


def main():
    shop = (load("role_shop.json").get("rows") or [])
    adv = (load("role_advance.json").get("roles") or {})
    names = (load("role_names.json").get("roles") or {})
    import peek_quest as P
    _f, roles = P.table("role")

    def final_role(rid):
        seen = set()
        r = int(rid)
        while r and r not in seen:
            seen.add(r)
            nxt = int((adv.get(str(r)) or {}).get("next") or 0)
            if not nxt:
                return r
            r = nxt
        return r

    seen = set()
    out = []
    skipped = []
    for row in shop:
        try:
            rid = int(row.get("role") or 0)
            nt = int(row.get("notify") or 0)
        except (TypeError, ValueError):
            continue
        if rid <= 0 or not (nt & 4):
            continue
        fr = final_role(rid)
        if fr in seen:
            continue
        seen.add(fr)
        a = adv.get(str(fr)) or {}
        row_d = roles.get(fr) or roles.get(str(fr)) or {}
        rarity = int(a.get("rarity") or row_d.get("_rarity") or 0)
        if rarity != 6:
            skipped.append((rid, fr, rarity))
            continue
        cls = int(row_d.get("_class") or 0)
        nm = (names.get(str(fr)) or {}).get("name") or ""
        if not nm:
            skipped.append((rid, fr, "noname"))
            continue
        out.append({"role": fr, "name": nm, "cls": cls, "rarity": 6})

    out.sort(key=lambda x: (x["cls"], x["name"], x["role"]))
    dst = os.path.join(HERE, "gm_role_catalog.json")
    # 2026-10-29：保留已有三语名（本脚本只算日文名）。
    old_names = {}
    try:
        with io.open(dst, encoding="utf-8") as f:
            for r in json.load(f):
                try:
                    old_names[int(r.get("role"))] = r.get("names") or {}
                except (TypeError, ValueError):
                    pass
    except (OSError, ValueError):
        pass
    for x in out:
        x["names"] = old_names.get(x["role"]) or {
            "jp": x["name"], "cn": x["name"], "en": x["name"]}
    with io.open(dst, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    from collections import Counter
    c = Counter(x["cls"] for x in out)
    print("written", dst, len(out), "roles")
    print("by class (1=防 2=攻 3=支):", dict(c))
    print("skipped", len(skipped), skipped[:10])
    for x in out[:6]:
        print(" ", x)


if __name__ == "__main__":
    main()
