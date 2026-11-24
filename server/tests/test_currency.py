"""货币规则。"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_CURRENCY, S_CURRENCY                      # noqa: E402
from server.modules import currency as M                           # noqa: E402
from server.services import currency as N                          # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402


def test_spend_needs_all_and_keeps_paid_part():
    s = {"currencies": {"1": [100, 30], "16": 500}}                 # 旧档也可能是单个整数
    assert N.can_pay(s, [(1, 60), (1, 40)]) and not N.can_pay(s, [(1, 60), (1, 41)])
    assert N.spend(s, [(1, 60), (16, 600)]) == (False, []) and s["currencies"]["1"] == [100, 30]
    ok, upd = N.spend(s, [(1, 60), (16, 100)])
    assert ok and s["currencies"] == {"1": [40, 30], "16": [400, 0]}
    assert [json.loads(u) for u in upd] == [{"type": 1, "amount_r": 30, "amount_v": 40},
                                            {"type": 16, "amount_r": 0, "amount_v": 400}]


def test_grant_and_new_player():
    s = {}
    assert N.get(s, 16) == 0 and N.grant(s, 16, 250)[0] == 250 and N.grant(s, 16, 0) == (250, [])


def test_sync():
    r = Router()
    M.register(r)
    session = {"currencies": {"16": [9000, 0], "64": [5, 0]}, "quests": {"1": 1}}
    out = r.dispatch(Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), session), Rpc.make(S_CURRENCY, u32=[[256]]))
    assert out[0].index == C_CURRENCY and out[0].u32 == ((512,),) and out[0].s32 == ((),)
    c = json.loads(out[0].strs[0][0])["currencies"]
    assert set(c) == {"1", "16", "32", "33", "34", "35", "36", "37", "38", "48", "64"}
    assert c["16"] == {"type": 16, "amount_r": 0, "amount_v": 9000}


def test_server_time_and_incentive_requests_are_answered():
    """公告面板每次打开都问服务器时间；充值奖励三条先回"没有数据"（付费功能不做），都不能没有应答。"""
    r = Router()
    M.register(r)
    at = datetime(2026, 11, 11, 3, 0, tzinfo=timezone.utc)
    call = lambda cmd: r.dispatch(Ctx(FixedClock(at), {}), Rpc.make(S_CURRENCY, u32=[[cmd]]))
    [t] = call(M.SERVER_TIME)
    assert t.index == C_CURRENCY and t.u32 == ((767,),) and t.s32 == ((int(at.timestamp()),),) and t.strs == ((),)
    assert all(x.index == C_CURRENCY and x.strs == ((),) for cmd in (259, 260, 261) for x in call(cmd))
    assert [(x.u32, x.s32) for cmd in (259, 260, 261) for x in call(cmd)] == [(((515,),), ((0,),)), (((516,),), ((0,),)),
                                                                              (((517,),), ((0,),))]


def test_bc_is_spent_free_part_first_then_paid_part():
    s = {"currencies": {"1": [100, 30]}}                            # 无偿 70、有偿 30
    N.spend(s, [(1, 60)])
    assert s["currencies"]["1"] == [40, 30]                         # 只花了无偿
    N.spend(s, [(1, 25)])
    assert s["currencies"]["1"] == [15, 15]                         # 无偿 10 花光，再花有偿 15


def test_paid_price_spends_only_the_paid_part_and_needs_enough_of_it():
    s = {"currencies": {"1": [100, 30]}}
    assert N.get(s, N.BC_REAL) == 30 and not N.can_pay(s, [(N.BC_REAL, 31)])
    assert N.spend(s, [(N.BC_REAL, 31)]) == (False, []) and s["currencies"]["1"] == [100, 30]
    ok, upd = N.spend(s, [(N.BC_REAL, 20), (1, 80)])                # 有偿 20 + 普通 BC 80（只剩 10 有偿 + 70 无偿，先花无偿 70，再花有偿 10）
    assert ok and s["currencies"]["1"] == [0, 0]
    assert len(upd) == 1 and json.loads(upd[0]) == {"type": 1, "amount_r": 0, "amount_v": 0}
    assert "2" not in s["currencies"]                               # 有偿 BC 不是单独存的货币


def test_a_failed_payment_does_not_create_empty_entries():
    s = {"currencies": {}}
    assert N.spend(s, [(N.BC_REAL, 1)]) == (False, []) and s["currencies"] == {}


def test_charge_adds_paid_principal_and_free_bonus_and_respects_the_cap():
    s = {"currencies": {"1": [10, 0]}}
    value, upd = N.charge(s, 120, 12)
    assert value == 142 and s["currencies"]["1"] == [142, 120] and json.loads(upd[0])["amount_r"] == 120
    N.grant(s, 1, 50)                                               # 玩出来的是无偿
    assert s["currencies"]["1"] == [192, 120]
    big = {"currencies": {"1": [N.BC_CAP - 5, 0]}}
    N.charge(big, 100, 20)
    assert big["currencies"]["1"] == [N.BC_CAP, 100]
    N.grant(big, 1, 10)
    assert big["currencies"]["1"][0] == N.BC_CAP


def test_paid_part_never_exceeds_the_total_and_granting_paid_bc_is_a_charge():
    s = {"currencies": {"1": [10, 50]}}                             # 旧档 / GM 可能留下有偿比总额大
    assert N.paid(s, 1) == 10 and N.get(s, N.BC_REAL) == 10 and not N.can_pay(s, [(N.BC_REAL, 30)])
    s = {"currencies": {"1": [100, 40]}}
    value, upd = N.grant(s, N.BC_REAL, 10)
    assert value == 110 and s["currencies"] == {"1": [110, 50]} and "2" not in s["currencies"]
    import pytest
    with pytest.raises(ValueError):
        N.set_value(s, N.BC_REAL, 5)
