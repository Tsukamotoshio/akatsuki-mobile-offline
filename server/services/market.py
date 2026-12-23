"""定时换货的商店（PlayerMarket）：ギルドショップ、武術大会的两家。纯函数，改的是存档字典；不行就抛 Refused，存档没动。

规则来自攻略 wiki：每天 0:00 / 9:00 / 12:00 / 18:00（日本时间）换货；花 BC 可以马上换一次，价格是 progressive_price.MarketRefreshPrice 那一列，一天到表尾为止（10 次）。
货单和价格在 rules/markets.json（wiki 的整张货单）。原版每次从里面抽几样，抽几样、怎么抽查不到，所以每次全摆出来，每样能买一次（自定）。

存档键 markets：{"day": 业务日, "used": {店: 今天花 BC 换了几次}, "shops": {店: {"slot": 哪一次换货（时间戳）, "version": 客户端带回来核对, "sold": [卖掉的位置]}}}。
"""
import json
import os
from datetime import timedelta

from ..core.clock import JST, business_day
from . import bag as B
from . import currency as CUR
from .bag import Rules
from .orbment import cost_parts
from .shop import fits_after

KEY = "markets"
HOURS = (0, 9, 12, 18)
GUILD = 3                                            # ギルドショップ的店号
KEYS, READ = (KEY, "currencies", "items", "item_slot_next"), ("orbments", "backpack_buys", "ship_bonus", "guild")
RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "markets.json")
_cache = {}


class Refused(Exception):
    pass


def shops():
    """{店: {"token", "goods"}}（读一次缓存）。"""
    if not _cache:
        with open(RULES, encoding="utf-8") as f:
            _cache.update({int(k): v for k, v in json.load(f)["shops"].items()})
    return _cache


def restocks(now):
    """(上一次换货, 下一次换货)。"""
    midnight = now.astimezone(JST).replace(hour=0, minute=0, second=0, microsecond=0)
    times = [midnight + timedelta(days=d, hours=h) for d in (0, 1) for h in HOURS]
    return max(t for t in times if t <= now), min(t for t in times if t > now)


def roll(st, now):
    """到了换货时间就换，过了日就清掉今天花 BC 换的次数。返回新的状态。"""
    day, slot = str(business_day(now)), int(restocks(now)[0].timestamp())
    st = {**(st or {})}
    if st.get("day") != day:
        st.update(day=day, used={})
    old = st.get("shops") or {}
    st["shops"] = {str(shop): old[str(shop)] if (old.get(str(shop)) or {}).get("slot") == slot else {"slot": slot, "version": max(slot, (old.get(str(shop)) or {}).get("version", 0) + 1), "sold": []}
                   for shop in shops()}
    return st


def _prices(design):
    return [row["MarketRefreshPrice"] for _, row in sorted(design.table("progressive_price").items()) if row["MarketRefreshPrice"] > 0]


def refresh(design, s, st, shop):
    """花 BC 换货。返回货币更新。"""
    prices, used = _prices(design), st["used"].get(str(shop), 0)
    if shop not in shops() or used >= len(prices):
        raise Refused("商店 %s 今天不能再换货" % shop)
    ok, updates = CUR.spend(s, [(CUR.BC, prices[used])])
    if not ok:
        raise Refused("BC 不够")
    st["used"][str(shop)] = used + 1
    here = st["shops"][str(shop)]
    here.update(version=here["version"] + 1, sold=[])
    return updates


def buy(design, s, st, shop, version, index):
    """买第 index 件（从 1 数）。返回 (背包变化, 货币更新)。"""
    here, goods = st["shops"].get(str(shop)), (shops().get(shop) or {}).get("goods") or []
    if not here or here["version"] != version:
        raise Refused("商店 %s 已经换货了" % shop)
    if not 1 <= index <= len(goods) or index in here["sold"]:
        raise Refused("第 %s 件不能买" % index)
    item, count, cost = goods[index - 1]
    currencies, tokens = cost_parts(design.row("cost", cost))
    equipped = B.equipped_slots(s.get("orbments"))
    if not CUR.can_pay(s, currencies) or any(B.count(s, i, equipped) < n for i, n in tokens):
        raise Refused("付不起")
    if not fits_after(design, s, {item: count}, dict(tokens), equipped):
        raise Refused("背包放不下")
    updates, changes = CUR.spend(s, currencies)[1] if currencies else [], []
    for i, n in tokens:
        changes += B.take(s, i, n, equipped)[1]
    changes += B.grant(s, Rules(design), item, count, False, None, equipped)
    here["sold"].append(index)
    return changes, updates


# ---- 下行 ----
def shop_json(design, st, shop):
    """客户端的 MarketShop。refresh_count 是还能花 BC 换几次；三段货里 B 段的卖掉后写「時間切れ更新」，都放在这一段。"""
    here, rule = st["shops"][str(shop)], shops()[shop]
    goods = {str(n): {"buy_limit": int(n not in here["sold"]), "cost_id": cost, "item_id": item, "item_cnt": count} for n, (item, count, cost) in enumerate(rule["goods"], 1)}
    return {"version": here["version"], "refresh_count": len(_prices(design)) - st["used"].get(str(shop), 0), "costitem": rule["token"], "m_Aitems": {}, "m_Bitems": goods, "m_Citems": {}}


def seconds_left(now):
    return int((restocks(now)[1] - now).total_seconds()) + 1
