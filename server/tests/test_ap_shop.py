"""买 AP、用 AP 药、快捷购买、AP 购买次数（services/ap_shop 和 modules/shop 的 261 – 264）。不依赖游戏数据，表是假的（数值照手游表）。"""
import copy
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import JST, FixedClock, business_day        # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_ENERGY, C_SHOP, S_SHOP  # noqa: E402
from server.modules import shop as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import ap_shop as AP                          # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services.role_training import Failed                   # noqa: E402
from server.tests import test_shop as TS                           # noqa: E402

POTION, NOT_POTION = 800, 801
PRICES = [50, 150, 200, 250, 300, 350, 400, 500, 600, 700, 800, -1]
TABLES = copy.deepcopy(TS.TABLES)
TABLES["item"][POTION] = {"_class": 11, "_param1": 995, "_setting": 14, "_storage_stack": 99}
TABLES["item"][NOT_POTION] = {"_class": 3, "_param1": 995, "_setting": 14, "_storage_stack": 99}
TABLES["trigger"] = {995: {"_aEnergyEnabled": True, "_aEnergyVal": 5}, 999: {"_aEnergyEnabled": True, "_aEnergyVal": 100}}
TABLES["progressive_price"] = {i + 1: {"_price": p} for i, p in enumerate(PRICES)}
TABLES["energy"] = {t: {"_energyDefault": d, "_energyCapDefault": c, "_energyAutoFillType": 0, "_energyAutoFillParam": p}
                    for t, (d, c, p) in {1: (40, 40, "360"), 16: (8, 8, "3600"), 17: (3, 3, "3600"), 256: (3, 3, "21600"), 4096: (10, 10, "900")}.items()}


class Design(TS.Design):
    def table(self, name):
        return TABLES.get(name, {})


D = Design()
R = EN.Rules(D)
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=JST)
TODAY = AP.day_number(business_day(NOW))
T0 = NOW.timestamp()


def setup(**extra):
    s = TS.setup(energies={"1": 20}, energy_cycle={"1": T0}, currencies={"1": [10000, 0], "16": [1000, 0]})
    s["items"][str(POTION)] = {"a": 3, "slot": 5, "bp": 3}
    s["item_slot_next"] = 6
    s.update(extra)
    return s


def test_price_follows_the_table_and_repeats_the_last_tier():
    assert [AP.price(D, i) for i in (1, 2, 3, 11, 12, 13)] == [50, 150, 200, 800, 800, 800]


def test_buy_ap_charges_the_tier_price_gives_100_and_may_exceed_the_cap():
    s = setup()
    r = AP.buy_ap(D, s, R, T0, TODAY)
    assert s["currencies"]["1"] == [9950, 0] and s["energies"]["1"] == 120 and s["buy_ap_times"] == 2 and s["buy_ap_day"] == TODAY and r["times"] == 2
    assert json.loads(r["ap_updates"][0])["energy"] == 120
    with pytest.raises(Failed, match="AP 已满"):                                                   # 超过上限之后不能再买
        AP.buy_ap(D, s, R, T0, TODAY)
    assert s["currencies"]["1"] == [9950, 0] and s["energies"]["1"] == 120


def test_buy_ap_second_purchase_uses_the_next_tier():
    s = setup(energies={"1": 20})
    AP.buy_ap(D, s, R, T0, TODAY)
    s["energies"]["1"] = 10
    AP.buy_ap(D, s, R, T0, TODAY)
    assert s["currencies"]["1"] == [10000 - 50 - 150, 0] and s["buy_ap_times"] == 3


def test_buy_ap_refusals_change_nothing():
    cases = [setup(energies={"1": 40}),                                                           # AP 已满
             setup(currencies={"1": [49, 0], "16": [1000, 0]}),                                   # BC 不够
             setup(buy_ap_day=TODAY, buy_ap_times=12)]                                           # 今天买满了
    for s in cases:
        before = copy.deepcopy(s)
        with pytest.raises(Failed):
            AP.buy_ap(D, s, R, T0, TODAY)
        assert s == before


def test_the_eleventh_purchase_is_the_last_of_the_day_and_a_new_day_starts_over():
    s = setup(buy_ap_day=TODAY, buy_ap_times=11, energies={"1": 5})
    AP.buy_ap(D, s, R, T0, TODAY)
    assert s["currencies"]["1"] == [10000 - 800, 0] and s["buy_ap_times"] == 12
    s["energies"]["1"] = 5
    with pytest.raises(Failed):
        AP.buy_ap(D, s, R, T0, TODAY)
    assert AP.times(s, TODAY) == 12 and AP.times(s, TODAY + 1) == 1
    s["energies"]["1"] = 5
    AP.buy_ap(D, s, R, T0, TODAY + 1)
    assert s["buy_ap_times"] == 2 and s["buy_ap_day"] == TODAY + 1 and s["currencies"]["1"] == [10000 - 800 - 50, 0]


def test_use_potion_adds_the_trigger_amount_per_item_and_may_exceed_the_cap():
    s = setup(energies={"1": 39})
    r = AP.use_potion(D, s, R, POTION, 2, T0)
    assert s["energies"]["1"] == 49 and TS.count(s, POTION) == 1 and r["changes"] and json.loads(r["ap_updates"][0])["energy"] == 49


def test_use_potion_refusals_change_nothing():
    for args, extra in (((POTION, 4), {}), ((POTION, 0), {}), ((NOT_POTION, 1), {}), ((99999, 1), {}), ((POTION, 1), {"energies": {"1": 40}})):
        s = setup(**extra)
        before = copy.deepcopy(s)
        with pytest.raises(Failed):
            AP.use_potion(D, s, R, *args, T0)
        assert s == before


def call(session, cmd, ints=(), at=NOW):
    router = Router()
    N.register(router)
    providers = TS.Legacy().providers()
    log = []
    providers.update(shop_bought=lambda items: log.append(("shop", items)), ap_bought=lambda: log.append(("ap",)),
                     roles_teams=lambda saved: saved, roles_sync=lambda teams: [], roles_got=lambda rids: None)
    ctx = Ctx(FixedClock(at), session, design=Design(), legacy=providers)
    out = router.dispatch(ctx, Rpc.make(S_SHOP, u32=[[cmd], list(ints)], strs=[[]]))
    return out, log


def test_buy_ap_route_replies_518_then_520_and_updates_energy_and_currency():
    s = setup()
    out, log = call(s, N.BUY_AP)
    order = [(r.index, r.u32[0][0]) for r in out]
    assert (C_CURRENCY, 513) in order and (C_ENERGY, 513) in order
    assert order[-2:] == [(C_SHOP, 518), (C_SHOP, 520)] and out[-2].u32 == ((518,), (0,)) and out[-1].u32 == ((520,), (2,)) and log == [("ap",)]
    assert s["energies"]["1"] == 120 and s["buy_ap_times"] == 2


def test_at_the_cap_both_reply_1_and_keep_the_save():
    """客户端只有收到 1 才弹「已到上限」。"""
    s = setup(energies={"1": 40})
    before = copy.deepcopy(s)
    assert call(s, N.USE_AP_ITEM, [POTION, 1])[0][0].u32 == ((519,), (1,))
    out, log = call(s, N.BUY_AP)
    assert [(r.index, r.u32) for r in out] == [(C_SHOP, ((518,), (1,)))] and s == before and not log


def test_buying_ap_without_enough_bc_replies_an_error_and_keeps_the_save():
    s = setup(currencies={})
    before = copy.deepcopy(s)
    out, log = call(s, N.BUY_AP)
    assert [(r.index, r.u32) for r in out] == [(C_SHOP, ((65535,), (7,)))] and s == before and not log


def test_ap_times_route_resets_on_a_new_day_without_changing_the_save():
    s = setup(buy_ap_day=TODAY, buy_ap_times=4)
    assert call(s, N.AP_TIMES)[0][0].u32 == ((520,), (4,))
    assert call(s, N.AP_TIMES, at=NOW + timedelta(days=1))[0][0].u32 == ((520,), (1,))
    assert s["buy_ap_times"] == 4


def test_use_potion_route_replies_519_after_the_backpack_and_energy_updates():
    s = setup(energies={"1": 30})
    out, _ = call(s, N.USE_AP_ITEM, [POTION, 2])
    order = [(r.index, r.u32[0][0]) for r in out]
    assert order.index((C_BACKPACK, 145)) < order.index((C_ENERGY, 513)) < order.index((C_SHOP, 519)) and out[-1].u32 == ((519,), (0,))
    assert s["energies"]["1"] == 40 and TS.count(s, POTION) == 1
    out, _ = call(s, N.USE_AP_ITEM, [POTION, 9])
    assert out[0].u32 == ((65535,), (7,)) and call(s, N.USE_AP_ITEM, [POTION])[0][0].u32 == ((65535,), (7,))


def test_quick_buy_route_replies_517_and_fails_with_6():
    s = setup()
    out, log = call(s, N.QUICK_BUY, [1, 2])
    assert out[-1].u32 == ((517,), ()) and s["shop_sold"] == {"1": 1, "2": 1} and log == [("shop", {TS.POTION: 3})]
    before = copy.deepcopy(s)
    assert call(s, N.QUICK_BUY, [99])[0][-1].u32 == ((65535,), (6,)) and call(s, N.QUICK_BUY, [])[0][-1].u32 == ((65535,), (6,)) and s == before
