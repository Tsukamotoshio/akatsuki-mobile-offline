"""商城（services/mall 和 modules/mall）：哪些商品现在有效、买一件（扣费 / 免费、限购和重置、放不下不买）、同步和购买的应答形状。不依赖游戏数据，表是假的。"""
import copy
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_MALL, C_OFFLINE_REWARD, S_MALL     # noqa: E402
from server.modules import mall as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import bag as B                               # noqa: E402
from server.services import mall as M                              # noqa: E402
from server.services.bag import Rules                             # noqa: E402
from server.services.rewards import Rewards                        # noqa: E402
from server.tests.test_role_training import Design as Base, TABLES as BASE_TABLES, role, state  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=JST)                     # 周五的中午
DAY = NOW.date()
POTION = 700
TABLES = copy.deepcopy(BASE_TABLES)
TABLES["item"].update({POTION: {"_class": 2, "_setting": 14, "_storage_stack": 99}})
TABLES["role"][66] = role(66, 66)
TABLES["giftbox"] = {301: {"_typeData": [1, 2], "_pidData": [16, POTION], "_amountData": [1000, 2], "_id": 301},
                     302: {"_typeData": [3], "_pidData": [66], "_amountData": [1], "_id": 302}}
TABLES["itemdrop"] = {}
ITEMS_OFF = {"_cItem%d%s" % (n, k): 0 for n in (1, 2, 3) for k in ("Id", "Cmp", "Val", "Backpack")}
TABLES["trigger"] = {900: {**ITEMS_OFF, "_cItemEnabled": True, "_cItem1Id": POTION, "_cItem1Cmp": 1, "_cItem1Val": 1, "_id": 900},
                     901: {**ITEMS_OFF, "_cPlatformEnabled": True, "_id": 901}}


def goods(rid, **kw):
    row = {"_id": rid, "_tab": 2, "_sort": 1, "_time_zone": 9, "_start_time": "", "_end_time": "", "_times_limited": 0, "_reset_type": 0, "_name": "g",
           "_goods_box": 301, "_currency_type": 1, "_price": 50, "_registration_id": "x", "_bonus_mail_id": 0, "_trigger_id": 0, "_holding_time": 0}
    row.update(kw)
    return row


TABLES["mall"] = {r["_id"]: r for r in (
    goods(1),                                                                           # BC 标价、不限购
    goods(2, _currency_type=2, _price=360, _times_limited=1, _reset_type=100),          # 有偿 BC：免费，每日限 1
    goods(3, _currency_type=16, _price=100),                                            # 米拉标价
    goods(4, _start_time="202306130000", _end_time="202306132359", _currency_type=0),   # 早就过期
    goods(5, _start_time="202601010000"),                                               # 开始了、没有结束
    goods(6, _start_time="203001010000"),                                               # 还没开始
    goods(7, _trigger_id=900, _currency_type=0),                                        # 要持有药
    goods(8, _trigger_id=901, _currency_type=0),                                        # 条件里有服务器没有的状态
    goods(9, _currency_type=0, _times_limited=2, _reset_type=301, _goods_box=302),      # 每周限 2、给角色
    goods(10, _currency_type=0, _holding_time=120),
    goods(11, _goods_box=0, _price=1),                                                            # 没有内容的 BC 商品
    goods(12, _currency_type=32, _price=3),                                                       # 七曜石标价
    goods(13, _goods_box=302, _price=10),                                               # BC 标价的角色商品
    goods(14, _currency_type=0, _price=480, _registration_id="local.bc.480.30", _goods_box=0),        # BC 充值行
    goods(15, _currency_type=0, _registration_id="com.some.sdk.sku"),                                 # 普通现金行：登记号不是充值格式
)}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return TABLES[name].get(rid) if name in ("mall", "trigger", "giftbox") else super().row(name, rid)


R_ = Rewards(TABLES["giftbox"], TABLES["itemdrop"])


def setup(**extra):
    s = state(roles_owned=[201], items={}, item_slot_next=1, currencies={"1": [500, 0], "16": [0, 0]}, quests={"1": {"status": 2}})
    s.update(extra)
    return s


def test_valid_goods_follow_time_window_and_trigger_and_record_the_first_time_seen():
    s = setup()
    data = M.valid_goods(Design(), s, NOW.timestamp(), DAY)["goods_dic"]
    assert sorted(int(k) for k in data) == [1, 2, 3, 5, 9, 10, 11, 12, 13, 14, 15]              # 过期、未开始、没持有药、条件无法判断的不出现
    assert data["10"]["time_limit_starting_time"] == int(NOW.timestamp()) and data["1"]["time_limit_starting_time"] == 0
    assert list(s["mall_start"]) == ["10"]                                              # 只记有 _holding_time 的
    later = M.valid_goods(Design(), s, NOW.timestamp() + 5000, DAY)["goods_dic"]
    assert later["10"]["time_limit_starting_time"] == int(NOW.timestamp())              # 开始时间只记第一次
    B.grant(s, Rules(Design()), POTION, 1, False, None, ())                             # 拿到药：触发器的条件满足了
    assert "7" in M.valid_goods(Design(), s, NOW.timestamp(), DAY)["goods_dic"]


def test_window_end_minute_counts_and_time_zone_is_applied():
    row = goods(0, _start_time="202611200000", _end_time="202611201200", _time_zone=9)
    assert M.in_window(row, NOW.timestamp() + 30) and not M.in_window(row, NOW.timestamp() + 61)
    utc = goods(0, _start_time="202611200300", _time_zone=0)                                        # UTC 03:00 = JST 12:00
    assert M.in_window(utc, NOW.timestamp()) and not M.in_window(utc, NOW.timestamp() - 60)         # 差一分钟还没开始（时区被忽略的话这里会过）


def test_bc_goods_charge_free_bc_first_paid_bc_goods_only_paid_bc_and_mira_goods_charge_mira():
    s = setup(currencies={"1": [400, 100], "16": [0, 0]})
    r = M.buy(Design(), s, 1, 1, NOW.timestamp(), DAY, R_)                              # 50 BC：先花无偿
    assert s["currencies"]["1"] == [350, 100] and s["currencies"]["16"][0] == 1000 and r["updates"]
    assert sum(x["a"] for x in s["items"].values()) == 2
    s = setup(currencies={"1": [100, 400], "16": [0, 0]})
    M.buy(Design(), s, 2, 1, NOW.timestamp(), DAY, R_)                                  # 有偿 BC 标价 360：只花有偿部分
    assert s["currencies"]["1"] == [100, 40]
    s = setup(currencies={"1": [500, 359], "16": [0, 0]})
    with pytest.raises(M.Refused) as e:
        M.buy(Design(), s, 2, 1, NOW.timestamp(), DAY, R_)                              # 有偿不够：无偿再多也不能付
    assert e.value.errno == M.CURRENCY_INSUFFICIENT and s["currencies"]["1"] == [500, 359]
    s = setup(currencies={"1": [0, 0], "16": [100, 0]})
    M.buy(Design(), s, 3, 1, NOW.timestamp(), DAY, R_)
    assert s["currencies"]["16"][0] == 1000                                             # 付 100 米拉得 1000 米拉


def test_refusals_change_nothing():
    s = setup(currencies={"1": [10, 0], "16": [0, 0], "32": [0, 0]})
    base = copy.deepcopy(s)
    cases = ((1, 1, M.CURRENCY_INSUFFICIENT), (99, 1, M.ILLEGAL_GOODS), (4, 1, M.ILLEGAL_PERIOD), (6, 1, M.ILLEGAL_PERIOD), (7, 1, M.ILLEGAL_PERIOD),
             (8, 1, M.ILLEGAL_PERIOD), (2, 0, M.ILLEGAL_TIMES), (2, 2, M.ILLEGAL_TIMES), (11, 1, M.ILLEGAL_GOODS), (12, 1, M.CURRENCY_INSUFFICIENT))
    for rid, times, errno in cases:
        with pytest.raises(M.Refused) as e:
            M.buy(Design(), s, rid, times, NOW.timestamp(), DAY, R_)
        assert e.value.errno == errno and s == base


def test_limits_count_per_period_and_reset_daily_and_weekly():
    s = setup(currencies={"1": [2000, 2000], "16": [0, 0]})
    M.buy(Design(), s, 2, 1, NOW.timestamp(), DAY, R_)
    with pytest.raises(M.Refused) as e:
        M.buy(Design(), s, 2, 1, NOW.timestamp(), DAY, R_)
    assert e.value.errno == M.ILLEGAL_TIMES
    assert M.valid_goods(Design(), s, NOW.timestamp(), DAY)["goods_dic"]["2"]["buy_times"] == 1
    tomorrow = DAY + timedelta(days=1)
    assert M.valid_goods(Design(), s, NOW.timestamp(), tomorrow)["goods_dic"]["2"]["buy_times"] == 0       # 业务日变了：重置
    M.buy(Design(), s, 2, 1, NOW.timestamp(), tomorrow, R_)
    s = setup(roles_owned=[201, 66])
    M.buy(Design(), s, 9, 2, NOW.timestamp(), DAY, R_)                                                    # 本周买满 2 份（给的是複製体）
    with pytest.raises(M.Refused):
        M.buy(Design(), s, 9, 1, NOW.timestamp(), DAY + timedelta(days=3), R_)                            # 下周一还在同一周（周四换周）
    M.buy(Design(), s, 9, 1, NOW.timestamp(), DAY + timedelta(days=7), R_)                                # 下周五是新的一周


def test_weekly_period_rolls_over_on_thursday():
    row = TABLES["mall"][9]
    wed, thu = datetime(2026, 11, 18, tzinfo=JST).date(), datetime(2026, 11, 19, tzinfo=JST).date()
    assert M.period(row, wed) != M.period(row, thu)
    assert M.period(row, thu) == M.period(row, thu + timedelta(days=6)) != M.period(row, thu + timedelta(days=7))


def test_role_goods_need_room_and_give_the_role():
    s = setup()
    r = M.buy(Design(), s, 9, 1, NOW.timestamp(), DAY, R_)
    assert 66 in s["roles_owned"] and r["roles"] == [66] and r["gave_roles"]
    s = setup(roles_owned=list(range(1, 50)) + [201])
    base = copy.deepcopy(s)
    with pytest.raises(M.Refused):
        M.buy(Design(), s, 9, 1, NOW.timestamp(), DAY, R_)
    assert s == base


def call(session, cmd, ints=()):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(NOW), session, design=Design())
    return router.dispatch(ctx, Rpc.make(S_MALL, s32=[[cmd], list(ints)], strs=[[]]))


def mall_out(out):
    return [o for o in out if o.index == C_MALL]


def test_sync_reply_lists_the_valid_goods_in_the_client_json():
    s = setup()
    out = call(s, N.SYNC)
    assert [(o.index, o.s32[0]) for o in out] == [(C_MALL, (257,))]
    data = json.loads(out[0].strs[0][0])["goods_dic"]
    assert sorted(int(k) for k in data) == [1, 2, 3, 5, 9, 10, 11, 12, 13, 14, 15]
    assert data["1"] == {"id": 1, "buy_times": 0, "handle_order": 0, "time_limit_starting_time": 0}
    assert s["mall_start"]["10"] == int(NOW.timestamp())                                  # 第一次出现的时间进了存档
    assert [o.s32[0] for o in call(s, N.RECORD, [3])] == [(257,)]


def test_buy_pushes_changes_then_the_grant_reply_then_a_fresh_sync_and_errors_carry_the_row():
    s = setup()
    out = call(s, N.BUY, [1, 1, 50, 1])
    assert any(o.index == C_BACKPACK for o in out) and any(o.index == C_CURRENCY for o in out)
    tail = mall_out(out)
    assert [o.s32[0] for o in tail] == [(259,), (257,)] and tail[0].s32[1] == (1,)
    assert json.loads(tail[1].strs[0][0])["goods_dic"]["1"]["buy_times"] == 1 and s["currencies"]["1"][0] == 450
    out = call(setup(currencies={"1": [10, 0]}), N.BUY, [1, 1, 50, 1])
    assert [(o.index, o.s32) for o in out] == [(C_MALL, ((65535,), (M.CURRENCY_INSUFFICIENT, 1)))]
    assert call(setup(), N.BUY, [])[0].s32[1][0] == M.ILLEGAL_GOODS


def test_full_roster_refuses_a_bc_priced_role_pack_without_charging():
    s = setup(roles_owned=list(range(1, 50)) + [201])
    base = copy.deepcopy(s)
    with pytest.raises(M.Refused):
        M.buy(Design(), s, 13, 1, NOW.timestamp(), DAY, R_)
    assert s == base and s["currencies"]["1"][0] == 500


def test_buying_a_role_pack_through_the_module_syncs_roles_after_the_changes():
    s = setup()
    out = call(s, N.BUY, [13, 0, 10, 1])
    assert 66 in s["roles_owned"] and s["currencies"]["1"][0] == 490
    assert [o.s32[0] for o in mall_out(out)] == [(259,), (257,)] and any(o.index == C_CURRENCY for o in out)


def test_other_game_currencies_are_charged_like_bc_and_mira():
    s = setup(currencies={"1": [500, 0], "16": [0, 0], "32": [5, 0]})
    M.buy(Design(), s, 12, 1, NOW.timestamp(), DAY, R_)
    assert s["currencies"]["32"][0] == 2 and s["currencies"]["1"][0] == 500                             # 七曜石标价：扣七曜石，不碰 BC


def test_charge_row_adds_paid_principal_and_free_bonus_without_a_goods_box_or_a_price():
    s = setup(currencies={"1": [10, 0], "16": [0, 0]})
    r = M.buy(Design(), s, 14, 1, NOW.timestamp(), DAY, R_)
    assert s["currencies"]["1"] == [40, 480] and r["got"]["currency"] == {1: 510} and r["updates"]
    assert s["mall_bought"]["14"][1] == 1
    assert M.charge_of(TABLES["mall"][14]) == (480, 30) and M.charge_of(TABLES["mall"][15]) is None and M.charge_of(TABLES["mall"][1]) is None
    M.buy(Design(), s, 14, 1, NOW.timestamp(), DAY, R_)                                               # 不限购：再点再得
    assert s["currencies"]["1"] == [70, 960]
    s = setup(currencies={"1": [0, 0], "16": [0, 0]})
    M.buy(Design(), s, 14, 1, NOW.timestamp(), DAY, R_)
    M.buy(Design(), s, 2, 1, NOW.timestamp(), DAY, R_)                                                # 充值得到的有偿 BC 能付有偿 BC 标价的礼包（360）
    assert s["currencies"]["1"] == [30, 120]


def test_charge_row_reports_what_was_actually_added_at_the_holding_cap():
    s = setup(currencies={"1": [99999999 - 100, 0], "16": [0, 0]})
    r = M.buy(Design(), s, 14, 1, NOW.timestamp(), DAY, R_)
    assert r["got"]["currency"] == {1: 100} and s["currencies"]["1"] == [99999999 - 100, 100]


def test_the_first_charge_mails_its_bonus_once(monkeypatch):
    monkeypatch.setitem(TABLES, "mail", {M.FIRST_MAIL: {"_id": M.FIRST_MAIL, "_subject": 1, "_content": 2, "_gift": 302}})
    s = setup(currencies={"1": [900, 900], "16": [0, 0]})
    call(s, N.BUY, [1])
    assert not s.get("mails")                                                                         # 花 BC 不算充值
    s["mails"] = [{"uid": str(n)} for n in range(M.full.__globals__["MAILBOX_CAP"])]
    call(s, N.BUY, [14])
    assert not s.get(M.FIRST_CHARGE)                                                                  # 信箱满了，下次再寄
    s["mails"] = []
    out = call(s, N.BUY, [14])
    assert [(m["uid"], m["giftbox"]) for m in s["mails"]] == [("first-charge", 302)]
    [record] = [o for o in out if o.index == C_CURRENCY and o.u32 == ((516,),)]
    assert record.s32 == ((1,),) and json.loads(record.strs[0][0]) == {"1": 1}
    call(s, N.BUY, [14])
    assert len(s["mails"]) == 1


def test_the_offline_bonus_day_pass_costs_paid_bc_and_sells_once_a_day(monkeypatch):
    monkeypatch.setitem(TABLES["mall"], M.OR.GOODS, goods(M.OR.GOODS, _tab=99, _currency_type=2, _price=300, _goods_box=0))
    s = setup(currencies={"1": [500, 0]})
    assert call(s, N.BUY, [M.OR.GOODS])[0].s32[1][0] == M.CURRENCY_INSUFFICIENT and not (s.get(M.OR.KEY) or {}).get("paid")          # 无偿 BC 不能买
    M.CUR.charge(s, 700, 0)
    out = call(s, N.BUY, [M.OR.GOODS])
    [told] = [o for o in out if o.index == C_OFFLINE_REWARD]
    assert told.u32[0] == (19,) and json.loads(told.strs[0][0]) == {"high_time_stamp": int(NOW.timestamp())} and s["currencies"]["1"] == [500, 400]
    assert call(s, N.BUY, [M.OR.GOODS])[0].s32[1][0] == M.ILLEGAL_TIMES and s["currencies"]["1"] == [500, 400]


def test_brawl_passes_are_free_and_sold_only_in_their_own_week(monkeypatch):
    rows = {20 + n: goods(20 + n, _currency_type=0, _times_limited=1, _registration_id="local.brawl.%d" % n) for n in range(5)}
    monkeypatch.setitem(TABLES, "mall", rows)
    day = lambda n: datetime(2023, 6, 1 + n, 12, tzinfo=JST)                               # 2023-06-01 是第一周的周四
    on_sale = lambda now, s: list(M.valid_goods(Design(), s, now.timestamp(), now.date())["goods_dic"])
    assert [on_sale(day(n), setup()) for n in (0, 6, 7, 28)] == [["20"], ["20"], ["21"], ["24"]]
    s, now = setup(), day(7)
    assert M.buy(Design(), s, 21, 1, now.timestamp(), now.date(), R_)["got"]["items"] and s["currencies"]["1"] == [500, 0]
    for row in (20, 21):                                                                  # 不是这一周的、领过的
        with pytest.raises(M.Refused):
            M.buy(Design(), s, row, 1, now.timestamp(), now.date(), R_)


def test_pass_rows_give_the_items_the_vip_stages_ask_for():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "design", "mall_charge.py")
    spec = importlib.util.spec_from_file_location("t_mall_charge", path)
    C = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(C)
    boxes = {b["_id"]: b for b in C.giftbox_rows()}
    given = [(r["_registration_id"], boxes[r["_goods_box"]]["_typeData"][1], boxes[r["_goods_box"]]["_pidData"][1]) for r in C.pass_rows()]
    assert given == [("local.brawl.%d" % n, 2, 7170 + n) for n in range(5)] and all(M.charge_of(r) is None and r["_price"] > 0 for r in C.pass_rows())
