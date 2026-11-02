"""导出购买用的最小设计数据：servers/shop_meta.json。

运行时（game_server 的 uv run python）没有 UnityPy / design_data.json 也太肥，
所以离线把商店购买需要的两张表抽出来：

    {"shops": {<shop表行id>: {"item": 商品itemId, "cost": costId,
                              "ptype": productType, "shop": shopId}},
     "costs": {<cost id>: [[currencyType, amount], ...],   # 货币部分
                          [[...], ...]}}                    # 物品部分（itemId, amount）

cost 表结构（反编译考证）：_currType[8]/_currAmount[8]/_itemId[8]/_itemAmount[8]。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "shop_meta.json")


def main():
    _, SH = P.table("shop")
    _, CO = P.table("cost")

    shops = {}
    cost_ids = set()
    for rid, r in SH.items():
        cid = int(r.get("_cost") or 0)
        # prop = _proportion/10000（客户端 DesignShopRow.Proportion 同式；
        # 耀晶片卖却的米拉额与购买价都乘它，2026-10-12 深夜7 支持 259 时加）
        shops[str(rid)] = {"item": int(r.get("_itemId") or 0),
                           "cost": cid,
                           "ptype": int(r.get("_productType") or 0),
                           "shop": int(r.get("_shopId") or 0),
                           "prop": round(float(r.get("_proportion") or 10000)
                                         / 10000.0, 4)}
        if cid:
            cost_ids.add(cid)

    costs = {}
    for cid in cost_ids:
        r = CO.get(cid) or {}
        cur = []
        itm = []
        for t, a in zip(r.get("_currType") or [], r.get("_currAmount") or []):
            t, a = int(t or 0), int(a or 0)
            if t and a:
                cur.append([t, a])
        for i, a in zip(r.get("_itemId") or [], r.get("_itemAmount") or []):
            i, a = int(i or 0), int(a or 0)
            if i and a:
                itm.append([i, a])
        costs[str(cid)] = [cur, itm]

    data = {"shops": shops, "costs": costs}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("写出 %s：shop 行 %d / cost %d" % (OUT, len(shops), len(costs)))
    for rid in ("1011", "1101"):
        print("  shop", rid, shops.get(rid), "->", costs.get(str(shops.get(rid, {}).get("cost"))))


if __name__ == "__main__":
    main()
