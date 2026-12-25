"""商店（services/shop 和 modules/shop）：开店、购买（限购、付不起、放不下整个不买）、耀晶片卖却。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_GENERAL, C_ROLE, C_SHOP, S_SHOP  # noqa: E402
from server.modules import shop as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import shop as SH                             # noqa: E402
from server.services.role_training import Failed                   # noqa: E402
from server.tests.test_role_training import Design as Base, Legacy, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402
from server.tests.counting import Counted  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
POTION, ORE, QUARTZ = 700, 701, 702
for iid, cls in ((POTION, 2), (ORE, 3), (QUARTZ, 6)):
    TABLES["item"][iid] = {"_class": cls, "_setting": 14, "_storage_stack": 99}
TABLES["role"][66] = role(66, 66)


def prod(i, shop=1, kind=1, obj=2, item=POTION, count=1, amount=-1, cost=1, prop=10000):
    return {"_id": i, "_shopId": shop, "_productType": kind, "_itemObjType": obj, "_itemId": item, "_itemCount": count, "_amount": amount, "_cost": cost,
            "_proportion": prop}


TABLES["shop"] = {r["_id"]: r for r in (prod(1, count=2), prod(2, amount=3, cost=2), prod(3, obj=3, item=66, cost=2), prod(4, obj=1, item=16, count=1000, cost=3),
                                        prod(5, item=QUARTZ, cost=1), prod(10, kind=2, item=32, cost=4), prod(11, shop=2, kind=2, item=33, cost=4, prop=8000))}
TABLES["cost"] = {1: {"_currType": [16], "_currAmount": [100], "_itemId": [], "_itemAmount": []},
                  2: {"_currType": [16], "_currAmount": [50], "_itemId": [ORE], "_itemAmount": [1]},
                  3: {"_currType": [], "_currAmount": [], "_itemId": [ORE], "_itemAmount": [2]},
                  4: {"_currType": [16], "_currAmount": [1000], "_itemId": [], "_itemAmount": []}}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


D = Design()


def setup(**extra):
    s = state(roles_owned=[201], items={str(ORE): {"a": 10, "slot": 1, "bp": 3}}, item_slot_next=2,
              currencies={"16": [1000, 0], "32": [10, 0], "33": [10, 0]})
    s.update(extra)
    return s


def count(s, iid):
    return sum(r["a"] for k, r in s["items"].items() if int(k.split("@")[0]) == iid)


def test_buy_pays_the_cost_row_per_unit_and_gives_the_per_unit_count():
    s = setup()
    r = SH.buy(D, s, [1], [3])
    assert s["currencies"]["16"] == [700, 0] and count(s, POTION) == 6 and s["shop_sold"] == {"1": 3} and r["items"] == {POTION: 6}


def test_buy_takes_cost_items_and_a_cart_of_several_rows_is_summed():
    s = setup()
    SH.buy(D, s, [2, 3, 4], [1, 1, 2])
    assert s["currencies"]["16"] == [1000 - 50 - 50 + 2000, 0] and count(s, ORE) == 10 - 1 - 1 - 4 and s["roles_owned"] == [201, 66]
    assert count(s, POTION) == 1 and s["shop_sold"] == {"2": 1, "3": 1, "4": 2}


def test_buy_refusals_change_nothing():
    base = setup(shop_sold={"2": 2}, roles_owned=list(range(1, 50)) + [201])
    for rows, amounts in (([], []), ([1], []), ([1, 2], [1]), ([1], [0]), ([99], [1]), ([10], [1]), ([2], [2]),                 # 限购 3、已售 2
                          ([1], [11]), ([3], [1]), ([2, 2], [1, 1])):                                                         # 付不起、角色栏满、同行叠加超限购
        s = copy.deepcopy(base)
        with pytest.raises(Failed):
            SH.buy(D, s, rows, amounts)
        assert s == base


def test_buy_refuses_when_the_new_items_need_a_slot_the_bag_does_not_have():
    s = setup(items={str(i): {"a": 1, "slot": i, "bp": 3} for i in range(1, 151)} | {str(ORE): {"a": 10, "slot": 200, "bp": 3}}, item_slot_next=201)
    with pytest.raises(Failed, match="背包"):
        SH.buy(D, s, [1], [1])
    assert count(s, ORE) == 10 and s["currencies"]["16"] == [1000, 0]


def test_sell_sepith_uses_the_proportion_and_the_per_unit_mira():
    s = setup()
    r = SH.sell_sepith(D, s, [10, 11], [2, 1])
    assert r["mira"] == 2000 + 800 and s["currencies"]["32"] == [8, 0] and s["currencies"]["33"] == [9, 0] and s["currencies"]["16"] == [3800, 0]
    for rows, amounts in (([1], [1]), ([10], [11]), ([], []), ([10], [0])):
        t = setup()
        with pytest.raises(Failed):
            SH.sell_sepith(D, t, rows, amounts)
        assert t == setup()


def call(session, cmd, ints=(), texts=()):
    router = Router()
    N.register(router)
    providers = Legacy().providers()
    bought = Counted()
    ctx = Ctx(None, session, design=Design(), legacy=providers, events=bought)
    out = router.dispatch(ctx, Rpc.make(S_SHOP, u32=[[cmd], list(ints)], strs=[list(texts)]))
    return out, bought


def test_routes_open_buy_and_sell_in_the_client_shapes():
    s = setup()
    out, _ = call(s, N.OPEN, [1])
    assert out[0].u32 == ((512,), (1, 1)) and json.loads(out[0].strs[0][0]) == {"products": {}}
    assert call(s, N.OPEN, [9])[0][0].u32 == ((65535,), (1,))
    out, bought = call(s, N.BUY, [1, 3], ["2", "1"])
    order = cmds(out)
    assert order.index((C_BACKPACK, 145)) < order.index((C_ROLE, 513)) < order.index((C_SHOP, 513)) and (C_CURRENCY, 513) in order
    assert out[order.index((C_SHOP, 513))].u32 == ((513,), (1, 3)) and out[order.index((C_SHOP, 513))].strs == (("2", "1"),) and bought == [{"shop": 1, "shop_item": 4}]
    assert json.loads(call(s, N.OPEN, [1])[0][0].strs[0][0]) == {"products": {"1": 2, "3": 1}}
    out, _ = call(s, N.SELL_SEPITH, [10], ["1"])
    assert out[-1].u32 == ((515,), (0,)) and s["currencies"]["32"] == [9, 0]


def test_failed_routes_reply_with_the_error_codes_and_keep_the_save():
    s = setup(roles_owned=list(range(1, 51)))
    before = copy.deepcopy(s)
    out, bought = call(s, N.BUY, [3], ["1"])
    assert cmds(out) == [(C_GENERAL, 530), (C_SHOP, 65535)] and out[-1].u32 == ((65535,), (2,)) and s == before and not bought
    assert call(s, N.BUY, [99], ["1"])[0][0].u32 == ((65535,), (2,)) and call(s, N.SELL_SEPITH, [1], ["1"])[0][0].u32 == ((65535,), (4,))
    assert call(s, N.BUY, [1], ["x"])[0][0].u32 == ((65535,), (2,)) and s == before


def test_a_shop_on_the_street_opens_the_shop_of_that_city_and_kind():
    tables = {"trigger": {27012: {"_aOpenShopEnabled": True, "_aOpenShopId": 12}, 27015: {"_aOpenShopEnabled": True, "_aOpenShopId": 15}, 9: {"_aOpenShopEnabled": False, "_aOpenShopId": 7}},
              "store": {7: {"_city": 101, "_storeType": 2}, 12: {"_city": 101, "_storeType": 2}, 32: {"_city": 301, "_storeType": 2}},
              "district_event": {1: {"_city_id": 101, "_npc_id": 1111, "_npc_icon": 509}, 2: {"_city_id": 101, "_npc_id": 5, "_npc_icon": 507}}}
    design = type("Tables", (), {"table": lambda self, name: tables[name]})()
    assert [SH.open_trigger(design, {"_city_id": city, "_npc_icon": icon}) for city, icon in ((101, 509), (301, 509), (101, 510), (301, 522), (101, 507))] == [27012, 0, 0, 27015, 0]
    assert SH.open_trigger(design, {}) == 0
    dots = ((101, 1111), (301, 1111), (101, 5), (101, 0))                  # 任务期间店主换了图标，还是开他的店
    assert [SH.open_trigger(design, {"_city_id": city, "_npc_id": npc, "_npc_icon": 519}) for city, npc in dots] == [27012, 0, 0, 0]
