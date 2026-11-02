# -*- coding: utf-8 -*-
"""导出指名召集表（role_shop）+ 系统定义（system_define）→ role_shop.json。

用户报"指名召集里推荐状足够以后点要请没反应"——排查实锤：
客户端点要请会发 S_ROLE_SHOP(730053871) 272 [roleID, tab, inviteCount]，
我们服务器没有这个模块的处理器 → 不回包 → 客户端等不到 528 → 无反应。
本表供 h_role_shop 校验/扣费/发角色用。

字段来源 DesignRoleShopRow（反编译 L149390）：
    _id _sort _roleID _itemID _itemCount CondQuestID _descriptID _notify

Notify 位（客户端 addRoleShopData，L343641）：
    bit4 → 页签 0（通常指名）  bit8 → 页签 1（密使）  其余 → 页签 2（一般）
    客户端发上来的 tab = NowTab（0/1/2），用于同 roleID 多行时定位。

费用模型（UICharExchange.SetInfo/Exchange L219329/L219370）：
    need_total = row.ItemCount * inviteCount
    先扣 推薦状（row.ItemID，Soul 袋）；不够的部分用**免换券**补：
    券 id 来自 system_define 15/16（FreeCoupon.getGounponInfo L281709，
    DefineInt=物品 id，也是 Soul 袋计数）。

用法: uv run --with UnityPy python servers/build_role_shop.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
FIX_DESIGN = os.path.join(ROOT, "webroot_fix", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "role_shop.json")


def find_rows(want, dirs=None):
    """在指定 design 目录里找 m_Name 的第一张表（叠加目录优先）。"""
    for d in (dirs or [DESIGN]):
        for r, _, fs in os.walk(d):
            for f in sorted(fs):
                p = os.path.join(r, f)
                try:
                    env = UnityPy.load(p)
                except Exception:
                    continue
                for o in env.objects:
                    if o.type.name != "MonoBehaviour":
                        continue
                    try:
                        d2 = o.read_typetree()
                    except Exception:
                        continue
                    if (d2.get("m_Name") or "").lower() == want:
                        return d2.get("_rows") or []
    return None


def main():
    # role_shop 已由 tools/shopfix/build_roleshop_all.py 在 webroot_fix 叠加
    # 里补全（一般页签全角色 + 衣装強化页签全衣装）——优先读叠加表。
    rows = find_rows("role_shop", [FIX_DESIGN, DESIGN])
    if rows is None:
        print("role_shop table not found!")
        return 1
    out = []
    for row in rows:
        rid = int(row.get("_id") or 0)
        if not rid:
            continue
        out.append({
            "id": rid,
            "role": int(row.get("_roleID") or 0),
            "item": int(row.get("_itemID") or 0),
            "need": int(row.get("_itemCount") or 0),
            "cond_quest": int(row.get("CondQuestID") or 0),
            "descript": int(row.get("_descriptID") or 0),
            "notify": int(row.get("_notify") or 0),
            "sort": int(row.get("_sort") or 0),
        })
    out.sort(key=lambda r: (r["sort"], r["id"]))

    define = {}
    for row in find_rows("system_define") or []:
        rid = int(row.get("_id") or 0)
        if rid:
            define[str(rid)] = int(row.get("_defineInt") or 0)

    data = {
        "rows": out,
        # 免换券（Soul 袋物品 id）：票 0=通常页签(SystemDefine 16) 1=密使页签(15)
        "coupon": {"0": define.get("16", 0), "1": define.get("15", 0)},
    }
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
    tabs = {}
    for r in out:
        t = 0 if (r["notify"] & 4) else (1 if (r["notify"] & 8) else 2)
        tabs.setdefault(t, []).append(r)
    print("role_shop: %d 行（页签分布 %s）+ coupon %s -> %s (%.1f KB)"
          % (len(out),
             {k: len(v) for k, v in sorted(tabs.items())},
             data["coupon"], OUT, os.path.getsize(OUT) / 1024.0))
    for probe in out[:6]:
        print("  ", probe)
    # 行内的 item 分布 + 抽查代表行
    items = sorted(set(r["item"] for r in out))
    print("  费用物品 id:", items[:10])
    return 0


if __name__ == "__main__":
    sys.exit(main())
