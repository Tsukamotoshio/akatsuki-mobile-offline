"""扭蛋的抽（services/gacha_draw 和 modules/gacha 的 1）。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import random
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import JST, FixedClock, business_day         # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_CURRENCY, C_GACHA, C_ROLE, C_GENERAL, S_GACHA  # noqa: E402
from server.modules import gacha as N                              # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import gacha_draw as GD                       # noqa: E402
from server.tests import test_shop as TS                           # noqa: E402
from server.tests.counting import Counted  # noqa: E402

NOW = datetime(2026, 11, 17, 12, 0, tzinfo=JST)
NOW_TEXT, DAY = "202611171200", business_day(NOW)
FAR = "205001010000"
TICKET = 186


def box(i, group, kind=1, method=1, method2=0, limit=0):
    return {"_id": i, "_gachaGroupId": group, "_boxType": kind, "_gachaMethod": method, "_gachaMethod2": method2, "_boxLimited": limit, "_lastOne": 0,
            "resetCost": 0, "_dailyGachaMethod": 0, "_spTicket4": 0, "_spTicket5": 0, "_spTicket6": 0, "_unlockNotify": 0, "_startTime": "201501010000", "_endTime": FAR,
            "_n_ratio": 0, "_hn_ratio": 0, "_r_ratio": 7000, "_sr_ratio": 3000, "_ssr_ratio": 500, "_ur_ratio": 0, "_le_ratio": 0}


def row(i, group, rarity, roles, ratios=None, marked=0, numbers=None):
    return {"_id": i, "_gachaGroupId": group, "_gachaLocked": 0, "_unlockNotify": 0, "_limitedSectionCheck": marked, "_gachaRarity": rarity,
            "_role": roles, "_roleRatio": ratios or [1] * len(roles), "_roleNumber": numbers or [1] * len(roles)}


def method(i, price_type, a, b, number_a=1, number_b=10, limited_b=0):
    return {"_id": i, "_priceType": price_type, "_priceA": a, "_numberA": number_a, "_priceB": b, "_numberB": number_b, "_limitedGroupA": 0, "_limitedGroupB": limited_b}


TABLES = copy.deepcopy(TS.TABLES)
TABLES["gacha_box"] = {b["_id"]: b for b in (
    box(20, 20, method=2, method2=3),                                  # 概率池：BC，付得起第二个抽法（券）就用券
    box(21, 21, method=4),                                             # 十连有限定格
    box(1, 1, kind=0, method=5, limit=2),                              # 教学 BOX：免费
    box(22, 22, kind=0, method=6, limit=12),                           # BOX：收物品
    box(23, 23, method=7))}                                            # 只有十连
TABLES["gacha_method"] = {m["_id"]: m for m in (method(2, -1, 250, 2250), method(3, TICKET, 1, 10), method(4, -1, 100, 1000, limited_b=1), method(5, 106, 1, 10),
                                                 method(6, 702, 1, 10), method(7, -1, 0, 500, number_a=0))}
TABLES["gacha"] = {r["_id"]: r for r in (
    row(1, 20, 3, [301, 302]), row(2, 20, 4, [401], [5]),
    row(3, 21, 3, [301]), row(4, 21, 5, [501, 502], [1, 1], marked=1),
    row(5, 1, 4, [601, 602]),
    row(6, 22, 3, [701, 702, 703], numbers=[5, 4, 3]),
    row(7, 23, 3, [801]))}
TABLES["item"][TICKET] = {"_class": 0, "_setting": 14, "_storage_stack": 99}
SP4, SP5 = 170, 171
TABLES["item"][SP4] = TABLES["item"][SP5] = {"_class": 0, "_setting": 14, "_storage_stack": 99}
TABLES["gacha_box"][25] = {**box(25, 25, method=8), "_dailyGachaMethod": 9, "_spTicket4": SP4, "_spTicket5": SP5}
TABLES["gacha_box"][26] = {**box(26, 26, kind=0, method=10, limit=3), "_lastOne": 951}
TABLES["gacha_box"][27] = {**box(27, 27, kind=0, method=10), "resetCost": 500}
TABLES["gacha_method"].update({8: method(8, -1, 250, 2250), 9: method(9, -1, 125, 0, number_b=0), 10: method(10, -1, 10, 100)})
TABLES["gacha"].update({r["_id"]: r for r in (row(10, 25, 3, [311]), row(11, 25, 4, [411]), row(12, 25, 5, [511]), row(13, 26, 3, [901], numbers=[3]),
                                              row(14, 27, 3, [902], numbers=[2]))})


class Design(TS.Design):
    def table(self, name):
        return TABLES.get(name, {})


D = Design()


def setup(**extra):
    s = TS.setup(currencies={"1": [5000, 0], "16": [1000, 0]}, roles_owned=[201])
    s.update(extra)
    return s


def draw(s, box_id, kind=1, number=1, seed=1):
    return GD.draw(D, s, box_id, kind, number, NOW_TEXT, DAY, random.Random(seed))


def test_single_draw_charges_bc_records_and_gives_one_instance():
    s = setup()
    r = draw(s, 20)
    assert len(r["rolled"]) == 1 and r["rolled"][0] in (301, 302, 401) and s["currencies"]["1"] == [4750, 0]
    assert s["gacha_draws"] == {"20": 1} and s["gacha_role_draws"] == {"20": {str(r["rolled"][0]): 1}}
    assert r["uids"] == ["role-local-%d" % r["rolled"][0]] and r["new_roles"] == r["rolled"] and r["updates"] and not r["changes"]


def test_singles_by_number_cost_per_pull_and_duplicates_become_copies():
    s = setup(roles_owned=[201, 301])
    r = draw(s, 21, 1, 5)
    assert len(r["rolled"]) == 5 and s["currencies"]["1"] == [4500, 0] and len(r["uids"]) == 5
    assert len(set(r["uids"])) == 5 and s["gacha_draws"] == {"21": 5}
    assert r["rolled"] == [301] * 5 and len(s["role_dupes"]["301"]) == 5 and r["new_roles"] == []                     # 已有的角色：每抽一个複製体


def test_ten_pull_charges_price_b_and_the_last_slot_comes_only_from_marked_rows():
    for seed in range(20):
        s = setup()
        r = draw(s, 21, 2, 0, seed)
        assert len(r["rolled"]) == 10 and s["currencies"]["1"] == [4000, 0]
        assert r["rolled"][-1] in (501, 502) and all(x == 301 or x in (501, 502) for x in r["rolled"][:-1])
    assert set(draw(setup(), 20, 2, 0, 3)["rolled"]) <= {301, 302, 401}                # 没有带标记的行的池：每抽独立
    assert any(draw(setup(), 21, 2, 0, seed)["rolled"][0] == 301 for seed in range(5))   # 前 9 格不限于带标记的行


def test_some_boxes_add_an_item_for_every_role_of_a_rarity(monkeypatch):
    monkeypatch.setattr(GD, "gifts", lambda: ({20: {3: (TICKET, 50)}}, {}))
    s = setup()
    rolled = draw(s, 20, kind=2)["rolled"]
    low = sum(rid in (301, 302) for rid in rolled)
    assert 0 < low < 10 and GD.B.count(s, TICKET) == 50 * low


def test_some_boxes_add_an_item_for_every_pull_or_only_for_ten_pulls(monkeypatch):
    monkeypatch.setattr(GD, "gifts", lambda: ({}, {20: {1: (TICKET, 1), 2: (TICKET, 10)}, 21: {2: (TICKET, 10)}}))
    for box, kind, number, want in ((20, 1, 1, 1), (20, 1, 3, 3), (20, 2, 0, 10), (21, 1, 1, 0), (21, 2, 0, 10)):
        s = setup()
        draw(s, box, kind, number)
        assert GD.B.count(s, TICKET) == want


def test_second_method_is_used_when_affordable_else_the_first():
    s = setup(items={str(TICKET): {"a": 10, "slot": 1, "bp": 3}}, item_slot_next=2)
    r = draw(s, 20, 2)
    assert s["currencies"]["1"] == [5000, 0] and TS.count(s, TICKET) == 0 and r["changes"] and not r["updates"]
    r = draw(s, 20, 2)
    assert s["currencies"]["1"] == [2750, 0]                                              # 券没了，退回 BC 2250


def test_refusals_change_nothing_and_carry_the_client_errno():
    cases = [(setup(), 999, 1, 1, GD.NOT_IN_TIME), (setup(), 20, 3, 1, GD.WRONG_METHOD), (setup(), 20, 1, 0, GD.WRONG_METHOD),
             (setup(), 20, 1, 51, GD.WRONG_METHOD), (setup(), 23, 1, 1, GD.WRONG_METHOD),                          # 23 没有单抽
             (setup(currencies={"1": [100, 0]}), 21, 2, 0, GD.NOT_ENOUGH),
             (setup(roles_owned=list(range(1, 50)) + [201]), 20, 2, 0, GD.OVERFLOW)]                                # 栏位只剩 0
    for s, box_id, kind, number, errno in cases:
        before = copy.deepcopy(s)
        with pytest.raises(GD.GachaError) as e:
            draw(s, box_id, kind, number)
        assert e.value.errno == errno and s == before


def test_tutorial_box_is_free_and_box_pools_do_not_repeat_a_share(monkeypatch):
    s = setup(currencies={})
    before = copy.deepcopy(s)
    with pytest.raises(GD.GachaError) as e:                                              # 限 1 次，一次要 5 个不行
        draw(s, 1, 1, 5)
    assert e.value.errno == GD.NUMBER_ERROR and s == before
    r = draw(s, 1, 1, 1)
    assert s.get("currencies") == {} and r["rolled"][0] in (601, 602) and s["gacha_draws"] == {"1": 1}
    s = setup(items={"702": {"a": 20, "slot": 1, "bp": 3}}, item_slot_next=2, roles_owned=[201])
    first = draw(s, 22, 2)
    assert sorted(first["rolled"]).count(701) <= 5 and TS.count(s, 702) == 10
    s["items"]["702"]["a"] = 20
    before = copy.deepcopy(s)
    with pytest.raises(GD.GachaError) as e:                                              # 剩 2 个，十连不够
        draw(s, 22, 2)
    assert e.value.errno == GD.NUMBER_ERROR and s == before
    monkeypatch.setattr(GD.schedule, "gacha_season", lambda box_id, day: "2026-11")
    second = draw(s, 22, 1, 2)
    assert s["gacha_box_season"] == {"22": "2026-11"}
    later = copy.deepcopy(s)
    later["items"]["702"]["a"] = 20
    monkeypatch.setattr(GD.schedule, "gacha_season", lambda box_id, day: "2026-12")
    with monkeypatch.context() as m:
        m.setattr(GD.GP, "is_limited", lambda box: True)
        m.setattr(GD.schedule, "is_active", lambda *a: True)
        rolled = draw(later, 22, 2)["rolled"]
    assert len(rolled) == 10                                        # 卡池界面开着跨了月：直接抽也是新的一箱
    assert sum(later["gacha_box_taken"]["22"].values()) == 10 and later["gacha_box_season"] == {"22": "2026-12"}
    monkeypatch.setattr(GD.schedule, "gacha_season", lambda box_id, day: "2026-11")
    assert len(second["rolled"]) == 2 and sum(s["gacha_box_taken"]["22"].values()) == 12
    assert sorted(first["rolled"] + second["rolled"]) == [701] * 5 + [702] * 4 + [703] * 3     # 一箱正好抽完，每份只出一次
    before = copy.deepcopy(s)
    with pytest.raises(GD.GachaError) as e:                                              # 抽空的 BOX 池（没有最后奖励、不能重置）不再开
        draw(s, 22, 1, 1)
    assert e.value.errno == GD.NOT_IN_TIME and s == before


def test_locked_rows_and_story_boxes_follow_the_quests():
    TABLES["gacha_box"][24] = {**box(24, 24, method=7), "_unlockNotify": 910206}
    TABLES["gacha"][8] = {**row(8, 20, 5, [901]), "_gachaLocked": 1, "_unlockNotify": 910206}
    TABLES["gacha"][9] = row(9, 24, 3, [902])
    TABLES["gacha_method"][7] = method(7, -1, 100, 500, number_a=1)
    TABLES["trigger"] = {910206: {"_id": 910206, "_cQuestEnabled": True, "_cQuestId": 206, "_cQuestCtype": 1, "_cQuestStatus": 4, "_cQuestStep": 0}}
    try:
        with pytest.raises(GD.GachaError) as e:
            draw(setup(), 24)
        assert e.value.errno == GD.NOT_IN_TIME
        done = setup(quests={"206": {"status": 4}})
        assert draw(done, 24)["rolled"] == [902]
        assert 901 in {rid for seed in range(60) for rid in draw(copy.deepcopy(done), 20, 2, 0, seed)["rolled"]}          # 解锁后锁定行进池
        assert 901 not in {rid for seed in range(60) for rid in draw(setup(), 20, 2, 0, seed)["rolled"]}
    finally:
        del TABLES["gacha_box"][24], TABLES["gacha"][8], TABLES["gacha"][9], TABLES["trigger"]


def test_daily_special_price_is_charged_once_a_day_and_recorded():
    s = setup()
    r = draw(s, 25)
    assert r["daily"] and s["currencies"]["1"] == [4875, 0] and s["gacha_daily"] == [25]
    r = draw(s, 25)
    assert not r["daily"] and s["currencies"]["1"] == [4625, 0] and s["gacha_daily"] == [25]       # 第二次回到原价 250
    t = setup()
    assert not draw(t, 25, 1, 2)["daily"] and "gacha_daily" not in t and t["currencies"]["1"] == [4500, 0]      # 两连不算
    broke = setup(currencies={"1": [100, 0]})
    with pytest.raises(GD.GachaError) as e:
        draw(broke, 25)
    assert e.value.errno == GD.NOT_ENOUGH


def test_sp_ticket_replaces_payment_and_guarantees_the_rarity():
    for seed in range(15):
        s = setup(items={str(SP5): {"a": 1, "slot": 1, "bp": 3}}, item_slot_next=2, gacha_daily=[25])
        r = GD.draw(D, s, 25, 1, 1, NOW_TEXT, DAY, random.Random(seed), 2)
        assert r["rolled"] == [511] and TS.count(s, SP5) == 0 and s["currencies"]["1"] == [5000, 0] and r["changes"]
    s = setup(items={str(SP4): {"a": 1, "slot": 1, "bp": 3}}, item_slot_next=2, gacha_daily=[25])
    assert {GD.draw(D, copy.deepcopy(s), 25, 1, 1, NOW_TEXT, DAY, random.Random(i), 1)["rolled"][0] for i in range(40)} <= {411, 511}
    for kind, number, sp, box_id, errno in ((1, 1, 2, 25, GD.NOT_ENOUGH), (2, 0, 1, 25, GD.WRONG_METHOD), (1, 2, 1, 25, GD.WRONG_METHOD),
                                            (1, 1, 3, 25, GD.WRONG_METHOD), (1, 1, 1, 20, GD.WRONG_METHOD), (1, 1, 9, 25, GD.WRONG_METHOD)):
        t = setup()
        before = copy.deepcopy(t)
        with pytest.raises(GD.GachaError) as e:
            GD.draw(D, t, box_id, kind, number, NOW_TEXT, DAY, random.Random(1), sp)
        assert e.value.errno == errno and t == before


def test_sp_ticket_does_not_use_up_the_daily_special_price():
    s = setup(items={str(SP4): {"a": 1, "slot": 1, "bp": 3}}, item_slot_next=2)
    r = GD.draw(D, s, 25, 1, 1, NOW_TEXT, DAY, random.Random(1), 1)
    assert not r["daily"] and "gacha_daily" not in s and s["currencies"]["1"] == [5000, 0]


def test_last_one_needs_an_empty_box_and_is_given_once():
    s = setup()
    before = copy.deepcopy(s)
    with pytest.raises(GD.GachaError) as e:
        GD.last_one(D, s, 26, NOW_TEXT, DAY)
    assert e.value.errno == GD.NOT_ALL and s == before
    draw(s, 26, 1, 3)
    assert 26 in GD.GP.valid_ids(D, s, NOW_TEXT, DAY)                                      # 抽空了但最后一个奖励还没领：还在列表里
    r = GD.last_one(D, s, 26, NOW_TEXT, DAY)
    assert r["rolled"] == [951] and r["new_roles"] == [951] and r["uids"] == ["role-local-951"] and 951 in s["roles_owned"]
    assert 26 not in GD.GP.valid_ids(D, s, NOW_TEXT, DAY)
    for box_id, errno in ((26, GD.NOT_IN_TIME), (23, GD.NOT_IN_TIME), (20, GD.NOT_IN_TIME)):
        with pytest.raises(GD.GachaError) as e:
            GD.last_one(D, s, box_id, NOW_TEXT, DAY)
        assert e.value.errno == errno


def test_reset_box_charges_and_forgets_the_draws():
    s = setup()
    draw(s, 27, 1, 2)
    assert s["gacha_draws"] == {"27": 2} and s["gacha_box_taken"]["27"]
    r = GD.reset_box(D, s, 27, NOW_TEXT, DAY)
    assert r["updates"] and s["currencies"]["1"] == [5000 - 20 - 500, 0] and s["gacha_draws"] == {} and s["gacha_box_taken"] == {} and s["gacha_role_draws"] == {}
    assert len(draw(s, 27, 1, 2)["rolled"]) == 2                                           # 又能抽满
    for box_id, cur, errno in ((26, 5000, GD.WRONG_METHOD), (27, 100, GD.WITHDRAW), (999, 5000, GD.NOT_IN_TIME)):
        t = setup(currencies={"1": [cur, 0]})
        before = copy.deepcopy(t)
        with pytest.raises(GD.GachaError) as e:
            GD.reset_box(D, t, box_id, NOW_TEXT, DAY)
        assert e.value.errno == errno and t == before


def call(session, ints, at=NOW):
    router = Router()
    N.register(router)
    log = Counted()
    ctx = Ctx(FixedClock(at), session, design=D, events=log)
    return router.dispatch(ctx, Rpc.make(S_GACHA, u32=[[1], list(ints)])), log


def test_route_syncs_roles_before_the_reply_and_replies_in_the_client_shape():
    s = setup()
    out, log = call(s, [21, 2, 0, 0, 0, 0])
    order = [(r.index, r.u32[0][0]) for r in out]
    assert order.index((C_CURRENCY, 513)) < order.index((C_ROLE, 513)) < order.index((C_GACHA, 2))
    reply = out[order.index((C_GACHA, 2))]
    assert reply.u32[0] == (2,) and reply.u32[1][:2] == (0, 0) and len(reply.u32[1]) == 12 and len(json.loads(reply.strs[0][0])) == 10
    assert log[0]["gacha"] == 10 and log.names == ["count", "gacha_drawn"] and s["gacha_draws"] == {"21": 10}


def test_route_reads_the_quests_for_unlock_conditions():
    TABLES["gacha_box"][24] = {**box(24, 24, method=7), "_unlockNotify": 910206}
    TABLES["gacha"][9] = row(9, 24, 3, [902])
    TABLES["gacha_method"][7] = method(7, -1, 100, 500, number_a=1)
    TABLES["trigger"] = {910206: {"_id": 910206, "_cQuestEnabled": True, "_cQuestId": 206, "_cQuestCtype": 1, "_cQuestStatus": 4, "_cQuestStep": 0}}
    try:
        s = setup(quests={"206": {"status": 4}})
        out, _ = call(s, [24, 1, 1, 0, 0, 0])
        assert out[-1].u32 == ((2,), (0, 0, 902)) and s["quests"] == {"206": {"status": 4}}
        assert call(setup(), [24, 1, 1, 0, 0, 0])[0][-1].u32 == ((2,), (0, 1))
    finally:
        del TABLES["gacha_box"][24], TABLES["gacha"][9], TABLES["trigger"]


def test_route_errors_reply_with_the_errno_and_keep_the_save():
    s = setup(roles_owned=list(range(1, 50)) + [201])
    before = copy.deepcopy(s)
    out, log = call(s, [20, 2, 0, 0, 0, 0])
    assert [(r.index, r.u32[0][0]) for r in out] == [(C_GENERAL, 530), (C_GACHA, 2)] and out[-1].u32 == ((2,), (0, 7)) and out[-1].strs == (("[]", "", ""),)
    assert s == before and not log
    s = setup()
    before = copy.deepcopy(s)
    assert call(s, [20, 2, 0, 1, 0, 0])[0][0].u32 == ((2,), (0, 2)) and call(s, [999, 1, 1, 0, 0, 0])[0][0].u32 == ((2,), (0, 1)) and s == before


def test_routes_for_daily_price_last_one_reset_and_new_day():
    s = setup()
    out, _ = call(s, [25, 1, 1, 0, 0, 0])
    order = [(r.index, r.u32[0][0]) for r in out]
    assert out[order.index((C_GACHA, 15))].u32 == ((15,), (0, 25)) and order.index((C_GACHA, 2)) < order.index((C_GACHA, 15))
    assert call(s, [25, 1, 1, 0, 0, 0])[0][-1].u32[0] == (2,) and (C_GACHA, 15) not in [(r.index, r.u32[0][0]) for r in call(s, [25, 1, 1, 0, 0, 0])[0]]
    out, _ = call(setup(), [25, 1, 1, 1, 0, 0])                                          # 没有保底券：回 3
    assert out[-1].u32 == ((2,), (0, 3)) and out[-1].strs == (("[]", "", ""),)
    router = Router()
    N.register(router)

    def go(session, cmd, box_id):
        return router.dispatch(Ctx(FixedClock(NOW), session, design=D), Rpc.make(S_GACHA, u32=[[cmd], [box_id]]))
    t = setup()
    assert go(t, 7, 26)[0].u32 == ((8,), (0, 8, 26))                                     # 还没抽空
    draw(t, 26, 1, 3)
    out = go(t, 7, 26)
    order = [(r.index, r.u32[0][0]) for r in out]
    assert order.index((C_ROLE, 513)) < order.index((C_GACHA, 8)) and out[-1].u32 == ((8,), (0, 0, 951)) and out[-1].strs == (('["role-local-951"]',),) and 951 in t["roles_owned"]
    assert go(t, 7, 26)[0].u32 == ((8,), (0, 1, 26))                                     # 领过的池已经不开
    u = setup()
    draw(u, 27, 1, 2)
    assert go(u, 9, 27)[-1].u32 == ((10,), (0, 0, 27, 1)) and u["gacha_draws"] == {}
    assert go(setup(currencies={"1": [1, 0]}), 9, 27)[0].u32 == ((10,), (0, 6, 27)) and go(setup(), 9, 26)[0].u32 == ((10,), (0, 2, 26))
    done = setup(gacha_daily=[25])
    ctx = Ctx(FixedClock(NOW), done, design=D)
    N.new_day(ctx, day="2026-11-18", previous="2026-11-17")
    ctx.commit()
    assert done["gacha_daily"] == [] and [(o.index, o.u32[0][0]) for o in ctx.out] == [(C_GACHA, 16)]
    quiet = Ctx(FixedClock(NOW), setup(), design=D)
    N.new_day(quiet, day="x", previous=None)
    assert quiet.out == []
