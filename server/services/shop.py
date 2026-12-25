"""商店（PlayerShop）：开店、购买、耀晶片卖却。纯函数，改的是存档字典 s；校验全过才改（抛 Failed 时 s 没动）。

数据：shop 表（一行一个商品：_shopId 哪家店、_productType 1 普通 / 2 耀晶片卖却、_itemObjType 1 货币 / 2 物品 / 3 角色、_itemId、_itemCount 每份的数量、
_amount 限购（-1 不限）、_cost → cost 表的货币 + 物品、_proportion 耀晶片卖却的比例 / 10000）。手游的 shop 表有 834 行，价格都是米拉 / 耀晶片 / 物品
（没有 BC 或充值货币标价的商品），所以不涉及「付费功能」。
购买（BuyItem）：请求是商品行 id 列表 + 各自的份数（strs）；一次可以买多行（客户端购物车）。全部行都要存在、是普通商品、没超限购、付得起（货币和物品）、
放得下（角色栏、背包占格数增加的包不超容量，同邮件）才一起买；有一行不行整个不买（客户端 BuyItemError 2）。已售数量记在 shop_sold {行 id: 份数}，
OpenShop 时发给客户端（它按 限购 − 已售 显示还能买几份）。
时间窗（_startTime / _duration，限时商品）客户端自己按时间显示，服务器不拦（「限时内容默认全开」）；限购的重置周期表里没有列，已售数量不重置。
耀晶片卖却（SellSepith）：行 _productType 2，_itemId 是耀晶片货币种类（32 – 38），得米拉 = cost 行里的米拉额 × 份数 × _proportion / 10000（向下取整，
客户端 CalcTotalMira 同式），付出 _itemCount × 份数 个耀晶片。
"""
import copy

from . import bag as B
from . import currency as CUR
from .bag import Rules
from .mail import bag_fits
from .orbment import cost_parts
from .role_instances import add_dupes, grant, slots_left
from .role_training import Failed

NORMAL, SELL_SEPITH = 1, 2
ICONS = {510: 1, 509: 2, 512: 3, 511: 4}         # 街区光点的图标 → store._storeType：武器、工房、雑貨、交換屋
SPECIAL_ICON, SPECIAL = 522, 15                   # 《特販ショップ》每座城市都是同一家
CURRENCY, ITEM, ROLE = 1, 2, 3
MIRA = CUR.MIRA


def _shop_icon(design, spot):
    """光点的商店图标，不是商店是 0。任务期间店主换成任务图标的光点（同城同一个 NPC），按他平时的图标算。"""
    icons = (*ICONS, SPECIAL_ICON)
    if spot.get("_npc_icon") in icons:
        return spot["_npc_icon"]
    who = (spot.get("_city_id"), spot.get("_npc_id"))
    return next((r["_npc_icon"] for r in design.table("district_event").values()
                 if who[1] and r["_npc_icon"] in icons and (r["_city_id"], r["_npc_id"]) == who), 0)


def open_trigger(design, spot):
    """街区光点（district_event 的行）是商店的，返回打开它的触发器，别的返回 0。301、501、601、701 的店客户端没有这种触发器。"""
    icon = _shop_icon(design, spot)
    if not icon:
        return 0
    triggers = {row["_aOpenShopId"]: i for i, row in design.table("trigger").items() if row["_aOpenShopEnabled"]}
    shops = [SPECIAL] if icon == SPECIAL_ICON else sorted(i for i, row in design.table("store").items() if (row["_city"], row["_storeType"]) == (spot["_city_id"], ICONS[icon]))
    return next((triggers[i] for i in shops if i in triggers), 0)


def sold_json(design, s, shop_id):
    sold = s.get("shop_sold") or {}
    rows = {str(i): int(sold[str(i)]) for i, r in design.table("shop").items() if r["_shopId"] == shop_id and int(sold.get(str(i)) or 0) > 0}
    return {"products": rows}


def has_shop(design, shop_id):
    return any(r["_shopId"] == shop_id for r in design.table("shop").values())


def fits_after(design, s, items, spend_items, equipped):
    """先扣费用物品再放新物品，占格数增加的包不超容量（在副本上试）。"""
    trial = {"items": copy.deepcopy(s.get("items") or {}), "item_slot_next": int(s.get("item_slot_next") or 1), "backpack_buys": s.get("backpack_buys"), "ship_bonus": s.get("ship_bonus"),
             "orbments": s.get("orbments")}
    for i, a in spend_items.items():
        B.take(trial, i, a, equipped)
    return bag_fits(design, trial, items, equipped)


def buy(design, s, rows, amounts):
    """购买。rows / amounts 一一对应。返回 {"changes", "updates", "gave_roles", "new_roles", "items": {物品: 数}}。"""
    if not rows or len(rows) != len(amounts) or any(n < 1 for n in amounts):
        raise Failed("请求不对")
    spend, spend_items, items, roles, currency = {}, {}, {}, {}, {}
    sold = s.get("shop_sold") or {}
    seen = {}
    for rid, n in zip(rows, amounts):
        row = design.row("shop", rid)
        if not row or row["_productType"] != NORMAL:
            raise Failed("商品 %s 不能买" % rid)
        seen[rid] = seen.get(rid, 0) + n
        if row["_amount"] >= 0 and int(sold.get(str(rid)) or 0) + seen[rid] > row["_amount"]:
            raise Failed("商品 %s 超过限购" % rid)
        curr, cost_items = cost_parts(design.row("cost", row["_cost"]))
        for t, a in curr:
            spend[t] = spend.get(t, 0) + a * n
        for i, a in cost_items:
            spend_items[i] = spend_items.get(i, 0) + a * n
        target = {CURRENCY: currency, ITEM: items, ROLE: roles}.get(row["_itemObjType"])
        if target is None:
            raise Failed("商品 %s 的类型 %s 不认识" % (rid, row["_itemObjType"]))
        target[row["_itemId"]] = target.get(row["_itemId"], 0) + row["_itemCount"] * n
    equipped = B.equipped_slots(s.get("orbments"))
    if not CUR.can_pay(s, sorted(spend.items())) or any(B.count(s, i, equipped) < a for i, a in spend_items.items()):
        raise Failed("付不起")
    if sum(roles.values()) > slots_left(s):
        raise Failed("角色栏放不下")
    if items and not fits_after(design, s, items, spend_items, equipped):
        raise Failed("背包放不下")

    paid, updates = CUR.spend(s, sorted(spend.items())) if spend else (True, [])
    if not paid:
        raise RuntimeError("费用校验过了却扣不掉")                              # 不该发生；调用方丢掉工作副本
    changes = []
    for i, a in spend_items.items():
        taken, more = B.take(s, i, a, equipped)
        if not taken:
            raise RuntimeError("物品 %d 校验过了却扣不掉" % i)
        changes += more
    for t, n in sorted(currency.items()):
        updates += CUR.grant(s, t, n)[1]
    for iid, n in sorted(items.items()):
        changes += B.grant(s, Rules(design), iid, n, False, None, equipped)
    new = []
    for r, n in sorted(roles.items()):
        if grant(s, r) == "new":
            new.append(r)
            n -= 1
        if n > 0:
            add_dupes(s, r, n)
    book = s.setdefault("shop_sold", {})
    for rid, n in seen.items():
        book[str(rid)] = int(book.get(str(rid)) or 0) + n
    return {"changes": changes, "updates": updates, "gave_roles": bool(roles), "new_roles": new, "items": items}


def sell_sepith(design, s, rows, amounts):
    """耀晶片卖却。返回 {"updates", "mira"}。"""
    if not rows or len(rows) != len(amounts) or any(n < 1 for n in amounts):
        raise Failed("请求不对")
    pay, mira = {}, 0
    for rid, n in zip(rows, amounts):
        row = design.row("shop", rid)
        if not row or row["_productType"] != SELL_SEPITH:
            raise Failed("商品 %s 不能卖" % rid)
        curr, _ = cost_parts(design.row("cost", row["_cost"]))
        unit = next((a for t, a in curr if t == MIRA), 0)
        if not unit:
            raise Failed("商品 %s 没有米拉价" % rid)
        pay[row["_itemId"]] = pay.get(row["_itemId"], 0) + row["_itemCount"] * n
        mira += int(unit * n * row["_proportion"] / 10000)
    if not CUR.can_pay(s, sorted(pay.items())):
        raise Failed("耀晶片不够")
    paid, updates = CUR.spend(s, sorted(pay.items()))
    if not paid:
        raise RuntimeError("费用校验过了却扣不掉")
    if mira:
        updates += CUR.grant(s, MIRA, mira)[1]
    return {"updates": updates, "mira": mira}
