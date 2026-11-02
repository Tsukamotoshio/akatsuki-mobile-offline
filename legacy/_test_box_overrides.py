# -*- coding: utf-8 -*-
"""盒子内容覆盖（wa273）自测：giftbox / itemdrop / 嵌套池 / 空覆盖 / 热加载。

不碰真实 box_overrides.json：把 box_overrides.PATH 指到 _tmp_ 临时文件。
"""
import io
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import box_overrides as BO  # noqa: E402
import design as D  # noqa: E402
import rewards as R  # noqa: E402

TMP = os.path.join(HERE, "_tmp_box_ov_test.json")
ORIG_PATH = BO.PATH
fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


def write(obj):
    with io.open(TMP, "w", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False))
    BO.reset_cache()


def out():
    return {"currency": {}, "items": {}, "roles": {}}


try:
    BO.PATH = TMP
    BO.reset_cache()

    # ---- 1) giftbox 覆盖：类型/ID/数量 → 直接发放 -------------------------
    write({"giftbox": {"1000251": [[1, 16, 2000], [2, 1014, 100]]}})
    row = R.gift_row(1000251)
    chk("1 giftbox arrays",
        row.get("_typeData") == [1, 2]
        and row.get("_pidData") == [16, 1014]
        and row.get("_amountData") == [2000, 100], row)
    o = out()
    chk("1 open giftbox", R.open_giftbox_into(1000251, o) is True, o)
    chk("1 currency+item",
        o["currency"].get(16) == 2000 and o["items"].get(1014) == 100, o)
    res = R.resolve_group(1000251)
    chk("1 resolve_group",
        res and res["currency"].get(16) == 2000
        and res["items"].get(1014) == 100, res)

    # ---- 2) itemdrop 覆盖：等概率抽一格 ----------------------------------
    write({"itemdrop": {"999998": [[2, 1014, 3], [1, 32, 7]]}})
    row2 = R.drop_row(999998)
    chk("2 itemdrop arrays",
        row2.get("_type") == [2, 1]
        and row2.get("_item") == [1014, 32]
        and row2.get("_amount") == [3, 7], row2)
    seen = set()
    for _ in range(200):
        o2 = out()
        R.roll_itemdrop_into(999998, o2)
        seen.add((tuple(o2["items"].items()), tuple(o2["currency"].items())))
    chk("2 both slots reachable", len(seen) == 2, seen)

    # ---- 3) 嵌套池：type4 → 另一个 itemdrop ------------------------------
    write({"itemdrop": {"999997": [[4, 999998, 1]],
                        "999998": [[2, 1014, 3], [1, 32, 7]]}})
    o3 = out()
    R.roll_itemdrop_into(999997, o3)
    chk("3 nested pool resolves",
        (o3["items"].get(1014) == 3 and o3["currency"].get(32) == 7)
        or (o3["items"].get(1014) == 3) or (o3["currency"].get(32) == 7), o3)

    # ---- 4) 空覆盖 = 清空盒子（行仍存在，内容为空） ---------------------
    write({"giftbox": {"999999": []}})
    row4 = R.gift_row(999999)
    chk("4 empty override row exists", row4 and row4.get("_id") == 999999, row4)
    o4 = out()
    chk("4 empty open returns True", R.open_giftbox_into(999999, o4) is True, o4)
    chk("4 empty content", not any(o4.values()), o4)

    # ---- 5) 没有覆盖 → 设计值原样 ----------------------------------------
    write({})
    gb = D.table("giftbox").get("1000251") or {}
    row5 = R.gift_row(1000251)
    chk("5 design fallback",
        row5 is not None and row5.get("_typeData") == gb.get("_typeData"), row5)
    chk("5 slots() None for miss", BO.slots("giftbox", 1000251) is None)

    # ---- 6) 热加载：改文件后 1 秒内生效 ---------------------------------
    write({"giftbox": {"1000251": [[1, 16, 1]]}})
    r6a = R.gift_row(1000251)
    write({"giftbox": {"1000251": [[1, 16, 99]]}})
    BO._state["ts"] = 0.0            # 跳过 1 秒节流
    r6b = R.gift_row(1000251)
    chk("6 hot reload",
        r6a.get("_amountData") == [1] and r6b.get("_amountData") == [99],
        (r6a, r6b))

    # ---- 7) 未知 id + 覆盖 → 也能开箱（训练/任务可引用新盒） ------------
    write({"giftbox": {"888888": [[3, 6601, 1]]}})
    o7 = out()
    R.open_giftbox_into(888888, o7)
    chk("7 override creates box", o7["roles"].get(6601) == 1, o7)
finally:
    BO.PATH = ORIG_PATH
    BO.reset_cache()
    try:
        os.remove(TMP)
    except OSError:
        pass

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
