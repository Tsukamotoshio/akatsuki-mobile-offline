# -*- coding: utf-8 -*-
"""导出战斗训练「关卡说明・食材ドロップ」→ training_food_drops.json。

数据链：
  training_event._rewardText → text（【食材ドロップ】+ 食材名列表）
  item._itemName → text（食材名 → item id）

产物：{trainingEventID: [[itemId, amount], ...]}，服务器在训练关胜利回城时
按表发放（training._grant_food_drops）。只处理文本里明确写「食材ドロップ」
的关卡（目前是探索指南 2001-2021）。

用法：uv run --offline --with UnityPy==1.25.4 python build_training_food_drops.py
"""
import io
import json
import os
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
import peek_quest as P  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "training_food_drops.json")


def build_item_names():
    """食材名 -> item id（同名优先 class=0 素材、再取最小 id）。"""
    _, items = P.table("item")
    best = {}
    for iid, row in items.items():
        name = (P.text_of(row.get("_itemName")) or "").strip()
        if not name:
            continue
        iid = int(iid)
        cls = int(row.get("_class") or 0)
        old = best.get(name)
        if old is None:
            best[name] = (iid, cls)
        else:
            oiid, ocls = old
            # 优先 class=0（素材/食材），其次最小 id
            if (cls == 0 and ocls != 0) or (cls == ocls and iid < oiid):
                best[name] = (iid, cls)
    return {n: v[0] for n, v in best.items()}


def parse_food_names(txt):
    names = []
    started = False
    for line in (txt or "").splitlines():
        s = line.strip()
        if "食材ドロップ" in s:
            started = True
            # 有些行可能「【食材ドロップ】食材A、食材B」
            tail = s.split("食材ドロップ", 1)[1].strip("】 ]:：")
            if tail:
                names.extend(tail.split("、"))
            continue
        if started and s:
            names.extend(re.split(r"[、,，]", s))
    return [n.strip() for n in names if n.strip()]


def main():
    names = build_item_names()
    _, te_rows = P.table("training_event")
    out = {}
    missing = {}
    for te, row in sorted(te_rows.items(), key=lambda kv: int(kv[0])):
        txt = P.text_of(row.get("_rewardText")) or ""
        if "食材ドロップ" not in txt:
            continue
        drops = []
        for name in parse_food_names(txt):
            iid = names.get(name)
            if not iid:
                missing.setdefault(name, []).append(int(te))
                continue
            drops.append([int(iid), 1])
        if drops:
            out[str(int(te))] = drops
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("训练食材掉落：%d 关 -> %s" % (len(out), OUT))
    for te in sorted(out, key=int):
        print("  %s: %s" % (te, out[te]))
    if missing:
        print("! 未匹配食材名：")
        for n, tes in missing.items():
            print("   %r @ %s" % (n, tes))
    else:
        print("全部食材名已匹配 item id")


if __name__ == "__main__":
    main()
