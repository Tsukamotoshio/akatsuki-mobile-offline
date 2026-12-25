"""训练活动（services/training_event 和 modules/training_event）：同步的五个字典、通关记账、进关的校验和花费、Sync / Execute 路由。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_ENERGY, C_LEVEL, C_TRAINING_EVENT, S_TRAINING_EVENT  # noqa: E402
from server.modules import training_event as N                    # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services import training_event as TE                  # noqa: E402
from server.tests.counting import Counted  # noqa: E402
from server.tests.squad import LEVEL  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=JST)                     # 周五（日曜 = 1 → 金曜 = 6）
NOW_TS = NOW.timestamp()
KEY = 8018


def row(te, **kw):
    r = {"_id": te, "_book": 1, "_chapter": 1, "_chapterStr": 0, "_difficulty": 0, "_type": 1, "_quest": 0, "_trigger": 0, "_action": 5001, "_ap": 5, "_dailyTimes": -1, "_cStage": 0, "_cTrigger": 0, "_weekday": "",
         "_dateStart": "", "_dateEnd": "", "_dateTimeZone": 9, "_consumItem": 0, "_closeRush": False, "_stageAchv": [0, 0, 0], "_rushGift": 0, "_rewardExp": 0}
    r.update(kw)
    return r


ITEMS_OFF = {"_cItem%d%s" % (n, k): 0 for n in (1, 2, 3) for k in ("Id", "Cmp", "Val", "Backpack")}
TABLES = {
    **LEVEL,
    "training_event": {r["_id"]: r for r in (
        row(1), row(2, _cStage=1), row(3, _weekday="6"), row(4, _weekday="2,3"), row(5, _dailyTimes=2),
        row(6, _dateStart="202611200000", _dateEnd="202611201159"), row(7, _dateStart="202611201200", _dateEnd="202611210600"),
        row(8, _quest=10), row(9, _cTrigger=900), row(10, _ap=0, _consumItem=KEY), row(11, _ap=50),
        row(12, _book=2, _weekday="6", _dateStart="202611200600", _dateEnd="202611210559"))},
    "quest": {10: {"_id": 10, "_stepCount": 1, "_triggerOnQualify": 0, "_triggerOnBrowse": 0, "_triggerOnReward": 0, "_stepTriggersOnCheck": [0] * 20}},
    "trigger": {900: {**ITEMS_OFF, "_aAvgEnabled": False, "_cItemEnabled": True, "_cItem1Id": KEY, "_cItem1Cmp": 1, "_cItem1Val": 1, "_id": 900}},
    "energy": {t: {"_energyDefault": d, "_energyCapDefault": c, "_energyAutoFillType": 0, "_energyAutoFillParam": p}
               for t, (d, c, p) in {1: (40, 40, "360"), 16: (8, 8, "3600"), 17: (3, 3, "3600"), 256: (3, 3, "21600"), 4096: (10, 10, "900")}.items()},
    "item": {KEY: {"_class": 2, "_setting": 14, "_storage_stack": 99}, TE.RUSH_ITEM: {"_class": 2, "_setting": 14, "_storage_stack": 999}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


D = Design()


def test_sync_data_has_all_five_dictionaries_with_string_keys():
    assert TE.sync_data({}) == {"hidden": {}, "reward": {}, "reset": {}, "entrance": {}, "purchase": {}}
    s = {"training_cleared": {"1001": 1}, "qb_entrance": {1002: 2}, "qb_purchase": {"1": 1}}
    assert TE.sync_data(s) == {"hidden": {}, "reward": {"1001": 1}, "reset": {}, "entrance": {"1002": 2}, "purchase": {"1": 1}}


def test_mark_cleared_is_idempotent_and_keeps_the_old_ones():
    s = {"training_cleared": {"1": 1}}
    TE.mark_cleared(s, 2)
    TE.mark_cleared(s, 2)
    TE.mark_cleared(s, "3")
    assert s["training_cleared"] == {"1": 1, "2": 1, "3": 1}


@pytest.fixture(autouse=True)
def no_historic(monkeypatch):
    """假表里的 2026 年日期窗是测试用的普通日期窗，不当历史关卡（真表按 2030 年分，历史关卡的测试自己设）。"""
    monkeypatch.setattr(TE, "HISTORIC_BEFORE", "000101010000")


def call(session, rid=7):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(NOW), session, design=D)
    return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[1]], u64=[[rid]]))


def test_sync_route_replies_with_the_request_id_the_server_time_and_the_five_dictionaries():
    s = {"training_cleared": {"5": 1}, "qb_entrance": {"6": 3}}
    [out] = call(s)
    assert out.index == C_TRAINING_EVENT and out.u32 == ((17,), (0, int(NOW_TS) + 9 * 3600)) and out.u64 == ((7,),)
    assert json.loads(out.strs[0][0]) == {"hidden": {}, "reward": {"5": 1}, "reset": {}, "entrance": {"6": 3}, "purchase": {}}


def test_a_new_day_resets_only_the_stages_with_a_limit():
    s = {"qb_entrance": {"5": 2, "1": 3, "99999": 4}}
    N.new_day(ctx := Ctx(FixedClock(NOW), s, design=D), "2026-11-20", "2026-11-19")
    ctx.commit()
    assert s["qb_entrance"] == {"1": 3, "99999": 4} and not ctx.out


def test_sync_execute_and_rush_are_the_taken_over_routes():
    router = Router()
    N.register(router)
    assert sorted(c for i, c in router.routes() if i == S_TRAINING_EVENT) == [1, 2, 4]      # Purchase 3 客户端不会发（_extraResetType 全是 0），留给旧实现


def stage_state(**extra):
    s = {"energies": {}, "items": {}, "item_slot_next": 1, "currencies": {}, "quests": {}, "player_lv": 1}
    s.update(extra)
    return s


def refused(te, s=None, now=NOW_TS):
    try:
        TE.startable(D, s or stage_state(), te, now)
    except TE.Refused:
        return True
    return False


def test_plain_stages_open_and_the_prerequisite_stage_must_be_cleared():
    assert not refused(1) and refused(2)
    assert not refused(2, stage_state(training_cleared={"1": 1}))
    assert TE.cleared(D, stage_state(training_cleared={"1": 1}), 1) and not TE.cleared(D, stage_state(), 1)


def test_weekday_is_counted_from_sunday_one_after_the_six_o_clock_reset():
    assert not refused(3) and refused(4)                                       # 周五 = 6
    before = datetime(2026, 11, 21, 5, 59, tzinfo=JST).timestamp()              # 周六 05:59：还算周五
    after = datetime(2026, 11, 21, 6, 0, tzinfo=JST).timestamp()
    assert not refused(3, now=before) and refused(3, now=after)
    sunday = datetime(2026, 11, 22, 7, 0, tzinfo=JST).timestamp()
    assert refused(4, now=sunday) and not refused(1, now=sunday)                # 周日 = 1，不在 2,3


def test_date_window_start_inclusive_end_exclusive_in_the_row_time_zone():
    assert not refused(6, now=NOW_TS - 120) and refused(6, now=NOW_TS - 60)    # 结束 11:59:00，不含
    assert refused(7, now=NOW_TS - 1) and not refused(7, now=NOW_TS)
    assert not refused(12) and refused(12, now=datetime(2026, 11, 21, 6, 0, tzinfo=JST).timestamp())


def test_quest_stage_needs_a_startable_quest_and_trigger_conditions_must_hold():
    assert not refused(8)                                                       # 任务表里有、没有接取条件 = 可接
    assert refused(9) and not refused(9, stage_state(items={str(KEY): {"slot": 1, "a": 1}}))


def test_daily_times_limit_counts_todays_entrances():
    assert not refused(5, stage_state(qb_entrance={"5": 1})) and refused(5, stage_state(qb_entrance={"5": 2}))


def test_unknown_stage_is_refused():
    assert refused(999)


def test_enter_spends_ap_and_counts_the_entrance():
    s = stage_state()
    r = TE.enter(D, s, EN.Rules(D), D.row("training_event", 1), 1, NOW_TS)
    assert len(r["ap_updates"]) == 1
    assert EN.get(s, EN.Rules(D), EN.ACTION, NOW_TS) == 35 and s["qb_entrance"] == {"1": 1}
    TE.enter(D, s, EN.Rules(D), D.row("training_event", 1), 1, NOW_TS)
    assert s["qb_entrance"] == {"1": 2}


def test_enter_refuses_without_enough_ap_or_the_item_and_takes_one_item():
    with pytest.raises(TE.Refused):
        TE.enter(D, stage_state(), EN.Rules(D), D.row("training_event", 11), 11, NOW_TS)            # 要 50 AP，只有 40
    with pytest.raises(TE.Refused):
        TE.enter(D, stage_state(), EN.Rules(D), D.row("training_event", 10), 10, NOW_TS)            # 缺入场道具
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    r = TE.enter(D, s, EN.Rules(D), D.row("training_event", 10), 10, NOW_TS)
    assert r["changes"] and s["items"][str(KEY)]["a"] == 1


def execute(session, te, calls=None, opens=True):
    """calls：按顺序记下剧情引擎做的事、开的战斗；应答的位置记 "reply"。"""
    router = Router()
    N.register(router)
    calls = calls if calls is not None else []
    ctx = Ctx(FixedClock(NOW), session, design=D)
    send = ctx.send

    def reply(index, **buckets):
        if index == C_TRAINING_EVENT:
            calls.append("reply")
        send(index, **buckets)
    ctx.send = reply
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(N.ST, "play", lambda ctx, ask, *args: calls.append((ask, *args)))
        patch.setattr(N.BF, "begin", lambda ctx, spec: calls.append(("battle", spec)) or opens)
        patch.setattr(N.TE, "battle_spec", lambda design, row: row["_id"])
        return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[2], [te]], u64=[[9]]))


def test_execute_updates_ap_then_replies_and_opens_the_battle():
    s = stage_state()
    calls = []
    out = execute(s, 1, calls)
    assert [o.index for o in out] == [C_ENERGY, C_TRAINING_EVENT]
    assert out[1].u32 == ((18,), (0, 1, 1, 0)) and out[1].u64 == ((9,),)             # [错误码, 关卡, 今天的进入次数, 通关标记]
    assert calls == ["reply", ("battle", 1)] and s["qb_entrance"] == {"1": 1}
    assert EN.get(s, EN.Rules(D), EN.ACTION, NOW_TS) == 35


def test_execute_with_an_entry_item_replies_and_pushes_the_backpack_change_through_a_real_work_copy():
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    calls = []
    out = execute(s, 10, calls)
    assert [o.index for o in out] == [C_BACKPACK, C_TRAINING_EVENT]            # AP 为 0 的关没有 AP 更新
    assert out[1].u32 == ((18,), (0, 10, 1, 0)) and s["items"][str(KEY)]["a"] == 1 and s["qb_entrance"] == {"10": 1}
    assert calls == ["reply", ("battle", 10)]


def test_a_route_that_fails_starts_and_changes_nothing(monkeypatch):
    def broken(*args):
        raise RuntimeError("拼背包推送出错")
    monkeypatch.setattr(N.B, "change_rpcs", broken)
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    calls = []
    assert execute(s, 10, calls) == []                                          # 路由出错：不应答、不提交
    assert calls == [] and s["items"][str(KEY)]["a"] == 2 and "qb_entrance" not in s


def test_execute_failure_replies_the_error_changes_nothing_and_starts_nothing():
    s = stage_state()
    calls = []
    out = execute(s, 2, calls)                                                  # 前置关卡没通关
    assert [o.u32 for o in out] == [((18,), (18,))] and out[0].u64 == ((9,),)
    assert calls == ["reply"] and "qb_entrance" not in s and not s["energies"]
    assert [o.u32 for o in execute(stage_state(), 11)] == [((18,), (18,))]      # AP 不够


def test_a_battle_that_does_not_open_costs_nothing_and_a_second_tap_is_refused():
    s = stage_state()
    assert [o.u32 for o in execute(s, 1, opens=False)] == [((18,), (18,))] and "qb_entrance" not in s and not s["energies"]
    execute(s, 1)
    calls, s["in_battle"] = [], True
    assert [o.u32 for o in execute(s, 1, calls)] == [((18,), (18,))] and calls == ["reply"] and s["qb_entrance"] == {"1": 1}


def win(monkeypatch, s, te):
    """打赢这一关。返回 (给了的, 达成的成就, 结算画面的奖励, 计数)。"""
    given, stars, counted = [], [], Counted()
    monkeypatch.setattr(N, "give", lambda ctx, got: given.append(got))
    monkeypatch.setattr(N.AN, "achieve", lambda ctx, ids: stars.extend(ids))
    ctx, reward = Ctx(FixedClock(NOW), s, design=D, events=counted), {"items": {}, "sepiths": {"16": 1}}
    for how in ("lost", "won"):
        N.battle_over(ctx, {"source": "training", "te": te}, {}, how, reward)
    ctx.commit()
    assert C_LEVEL not in [m.index for m in ctx.out]                                         # 等级等点完结算再推
    [got] = given
    return got, stars, reward, counted


def test_winning_a_stage_gives_its_gift_every_time_and_the_first_clear_gift_once(monkeypatch):
    TABLES["training_event"][21] = row(21, _rushGift=3003, _clearGift=3001, _rewardExp=30, _stageAchv=[5, 0, 6])
    TABLES["giftbox"] = {3001: {"_typeData": [1], "_pidData": [16], "_amountData": [7], "_id": 3001}, 3003: {"_typeData": [1, 2, 3], "_pidData": [16, KEY, 77], "_amountData": [9, 2, 1], "_id": 3003}}
    TABLES["itemdrop"], s = {}, {}
    got, stars, reward, counted = win(monkeypatch, s, 21)
    assert got == {"currency": {16: 16}, "items": {KEY: 2}, "roles": {77: 1}} and stars == [5, 6] and counted == [{"explore": 1}]
    assert reward == {"items": {str(KEY): 2}, "sepiths": {"16": 17}} and s["training_cleared"] == {"21": 1} and s["player_xp"] == 30
    assert win(monkeypatch, s, 21)[0]["currency"] == {16: 9} and not s.get(TE.PENDING)


def test_the_quest_of_a_stage_is_finished_when_the_panel_opens_again(monkeypatch):
    TABLES["training_event"][22] = row(22, _quest=11, _clearGift=3002)                       # 初回奖励归任务的报酬触发器
    TABLES["quest"][11] = {**TABLES["quest"][10], "_id": 11, "_stepTriggersOnCheck": [70] + [0] * 19}
    s, asked = {}, []
    assert win(monkeypatch, s, 22)[0]["currency"] == {} and s[TE.PENDING] == {"quest": 11} and s["training_cleared"] == {"22": 1}
    monkeypatch.setattr(N.ST, "play", lambda ctx, *args: asked.append(args))
    call(s)
    call(s)
    assert asked == [("server_trigger", 70)] and s[TE.PENDING] is None
    s["quests"] = {"11": {"status": 4}}
    win(monkeypatch, s, 22)
    assert not s[TE.PENDING]                                                                 # 任务早就做完了的，重打没有事


def test_a_win_saved_by_the_old_server_still_gives_its_gift(monkeypatch):
    TABLES["training_event"][31] = row(31, _rushGift=3003)
    TABLES["giftbox"], TABLES["itemdrop"] = {3003: {"_typeData": [1], "_pidData": [16], "_amountData": [9], "_id": 3003}}, {}
    given = []
    monkeypatch.setattr(N, "give", lambda ctx, got: given.append(got["currency"]))
    s = {TE.PENDING: {"te": 31, "quest": 0, "check": 0}}
    call(s)
    call(s)
    assert given == [{16: 9}]


def test_a_failing_finish_keeps_the_panel_working_and_is_tried_again(monkeypatch):
    TABLES["quest"][11] = {**TABLES["quest"][10], "_id": 11, "_stepTriggersOnCheck": [70] + [0] * 19}
    monkeypatch.setattr(N.ST, "play", lambda *args: 1 / 0)
    s = {TE.PENDING: {"quest": 11}}
    assert len(call(s)) == 1 and s[TE.PENDING] == {"quest": 11}


def test_lessons_play_their_story_and_other_quest_stages_just_finish():
    blank = {"_aAvgEnabled": True, "_aQuestId": 0, "_cQuestId": 0, "_cQuestEnabled": False, "_cQuestStatus": 0, "_aQuestEnabled": False, "_aQuestAtype": 0}
    TABLES["trigger"].update({801: {**blank, "_aAvgEnabled": False, "_aQuestId": 12}, 802: {**blank, "_cQuestId": 12, "_cQuestEnabled": True, "_cQuestStatus": 4},
                              803: {**blank, "_aQuestId": 12, "_aQuestEnabled": True, "_aQuestAtype": 1}})
    TABLES["quest"].update({q: {**TABLES["quest"][10], "_id": q} for q in (12, 13)})
    TABLES["training_event"].update({27: row(27, _type=0, _quest=12), 28: row(28, _type=2, _quest=13)})
    for te, quest, again, asked in ((27, 12, False, [("server_trigger", 803)]), (27, 12, True, [("server_trigger", 802)]), (28, 13, False, [("force_finish", 13)]), (28, 13, True, [])):
        calls = []
        execute(stage_state(**({"quests": {str(quest): {"status": 4}}} if again else {})), te, calls)
        assert calls == [("force_accept", quest), "reply", *asked]


def test_chest_stage_gives_rush_gift_each_time_and_clear_gift_the_first_time_and_marks_cleared():
    from server.services.rewards import Rewards
    TABLES["giftbox"] = {5001: {"_typeData": [1, 2], "_pidData": [16, KEY], "_amountData": [100, 1], "_id": 5001},
                         5002: {"_typeData": [2], "_pidData": [KEY], "_amountData": [2], "_id": 5002}}
    TABLES["itemdrop"] = {}
    TABLES["training_event"][23] = row(23, _type=2, _ap=0, _rushGift=5001, _clearGift=5002)
    rw = Rewards(TABLES["giftbox"], TABLES["itemdrop"])
    s = stage_state()
    r = TE.open_chest(D, s, 23, rw)
    assert r["got"] == {"currency": {16: 100}, "items": {KEY: 3}} and s["training_cleared"] == {"23": 1} and r["updates"] and r["changes"]
    r = TE.open_chest(D, s, 23, rw)
    assert r["got"] == {"currency": {16: 100}, "items": {KEY: 1}}                            # 第二次只有 _rushGift
    TABLES["training_event"][24] = row(24, _type=2, _ap=0, _rushGift=0, _clearGift=0)
    assert TE.open_chest(D, stage_state(), 24, rw)["got"] == {"currency": {}, "items": {}}   # 没有奖励的宝箱也算通关


def test_execute_on_a_chest_stage_replies_cleared_and_never_starts_the_old_battle_code():
    TABLES["giftbox"] = {5003: {"_typeData": [1], "_pidData": [16], "_amountData": [50], "_id": 5003}}
    TABLES["itemdrop"] = {}
    TABLES["training_event"][25] = row(25, _type=2, _ap=0, _rushGift=5003, _clearGift=0)
    s = stage_state()
    calls = []
    out = execute(s, 25, calls)
    assert [o.u32[0] for o in out] == [(513,), (18,)] and out[-1].u32 == ((18,), (0, 25, 1, 1))      # 货币更新、应答 [0, 关卡, 次数, 通关标记 1]
    assert calls == ["reply"] and s["training_cleared"] == {"25": 1} and s["currencies"]["16"] == [50, 0]


def test_execute_on_a_story_stage_without_a_quest_clears_it_and_opens_the_next_stage():
    TABLES["giftbox"] = {5004: {"_typeData": [1], "_pidData": [16], "_amountData": [30], "_id": 5004}}
    TABLES["itemdrop"] = {}
    TABLES["training_event"].update({27: row(27, _type=0, _ap=0, _action=1031, _clearGift=5004), 28: row(28, _cStage=27)})
    s = stage_state()
    with pytest.raises(TE.Refused):
        TE.startable(D, s, 28, NOW_TS)
    calls = []
    assert execute(s, 27, calls)[-1].u32 == ((18,), (0, 27, 1, 1))                           # 剧情由客户端自己放
    assert calls == ["reply"] and s["training_cleared"] == {"27": 1} and s["currencies"]["16"] == [30, 0]
    TE.startable(D, s, 28, NOW_TS)
    assert execute(s, 27, calls)[-1].u32 == ((18,), (0, 27, 2, 1)) and s["currencies"]["16"] == [30, 0]      # 重看不再给


RUSH_GIFT = 5100


def rush_setup(**stage_kw):
    TABLES["giftbox"] = {RUSH_GIFT: {"_typeData": [1], "_pidData": [16], "_amountData": [100], "_id": RUSH_GIFT}}
    TABLES["itemdrop"] = {}
    TABLES["training_event"][40] = row(40, **{"_ap": 5, "_rushGift": RUSH_GIFT, "_stageAchv": [901, 902, 0], "_rewardExp": 50, "_dailyTimes": 5, **stage_kw})
    return stage_state(items={str(TE.RUSH_ITEM): {"slot": 1, "a": 5}}, training_cleared={"40": 1}, achievements={"901": 1, "902": 1},
                       qb_entrance={"40": 1})


def do_rush(s, times, te=40):
    from server.services.rewards import Rewards
    return TE.rush(D, s, EN.Rules(D), Rewards(TABLES["giftbox"], TABLES["itemdrop"]), te, times, NOW_TS)


def test_rush_runs_the_stage_several_times_for_tickets_ap_and_one_gift_roll_each():
    s = rush_setup()
    r = do_rush(s, 3)
    assert r["got"] == {"currency": {16: 300}, "items": {}} and r["exp"] == 150 and r["entrance"] == 4 and s["qb_entrance"] == {"40": 4}
    assert s["items"][str(TE.RUSH_ITEM)]["a"] == 2                                          # 自動訓練チケット 每回 1 张
    assert EN.get(s, EN.Rules(D), EN.ACTION, NOW_TS) == 25                                  # 40 − 5 × 3
    assert s["currencies"]["16"] == [300, 0] and r["updates"] and r["changes"] and r["ap_updates"]


def test_rush_refuses_what_the_client_would_not_offer_and_changes_nothing_that_matters():
    for kw, times, mutate, why in [({}, 0, None, "回数"), ({}, 11, None, "回数"), ({"_closeRush": True}, 1, None, "不能扫荡"), ({"_rushGift": 0}, 1, None, "不能扫荡"),
                                   ({"_type": 2}, 1, None, "不能扫荡"),
                                   ({}, 5, None, "次数"),                                                # 今天剩 4 次，要 5 回
                                   ({}, 1, lambda s: s["achievements"].pop("902"), "评价星"),
                                   ({}, 1, lambda s: s.pop("training_cleared"), "评价星"),               # 没通关过
                                   ({}, 1, lambda s: s["items"].clear(), "チケット"),                    # 没有自動訓練チケット
                                   ({}, 3, lambda s: s["items"][str(TE.RUSH_ITEM)].update(a=2), "チケット"),
                                   ({"_ap": 50}, 1, None, "AP")]:
        s = rush_setup(**kw)
        if mutate:
            mutate(s)
        with pytest.raises(TE.Refused, match=why):
            do_rush(s, times)


def test_rush_accepts_the_edges_exactly_at_the_daily_limit_and_ten_runs_when_unlimited():
    s = rush_setup()
    assert do_rush(s, 4)["entrance"] == 5                                                   # 已进 1 次 + 4 = 限额 5
    s = rush_setup(_dailyTimes=-1, _ap=0)
    s["items"][str(TE.RUSH_ITEM)]["a"] = 10
    r = do_rush(s, 10)
    assert r["got"]["currency"] == {16: 1000} and r["entrance"] == 11 and str(TE.RUSH_ITEM) not in s["items"]      # 票用光，记录没了


def test_rush_with_a_full_bag_replies_the_error_and_leaves_the_whole_save_untouched(monkeypatch):
    import copy
    s = rush_setup()
    monkeypatch.setattr(TE, "bag_fits", lambda *a, **k: False)                              # AP、票这时已经在工作副本里扣了
    before = copy.deepcopy(s)
    out = rush_route(s, 40, 2)
    assert [o.index for o in out] == [C_TRAINING_EVENT] and out[0].u32 == ((20,), (20,))     # 只回错误：没有背包、AP 推送
    assert s == before


def rush_route(session, te, times, calls=None):
    router = Router()
    N.register(router)
    calls = calls if calls is not None else []
    counted = Counted()
    ctx = Ctx(FixedClock(NOW), session, design=D, events=counted)
    ctx.defer(lambda: calls.extend(counted) or [])
    return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[4], [te, times]], u64=[[9]]))


def test_rush_route_replies_the_five_ints_and_the_gift_json_adds_the_exp():
    s = rush_setup()
    calls = []
    out = rush_route(s, 40, 2, calls)
    assert [o.index for o in out][-2:] == [C_TRAINING_EVENT, C_LEVEL] and out[-2].u32 == ((20,), (0, 40, 100, 3, 0)) and out[-2].u64 == ((9,),)
    assert json.loads(out[-2].strs[0][0]) == {"currency": {"16": 200}, "item": {}, "role": {}}      # 三个键都要有，客户端的报告界面不认缺键
    assert calls == [{"rush": 2, "explore": 2}] and s["player_xp"] == 100 and s["qb_entrance"] == {"40": 3}


def test_rush_route_replies_the_error_and_changes_nothing_when_refused():
    s = rush_setup(_closeRush=True)
    calls = []
    out = rush_route(s, 40, 1, calls)
    assert [o.u32 for o in out] == [((20,), (20,))] and out[0].u64 == ((9,),)
    assert calls == [] and s["qb_entrance"] == {"40": 1} and s["items"][str(TE.RUSH_ITEM)]["a"] == 5


# ---- T5：历史关卡（日期窗已过的活动关卡、大乱闘）靠 hidden 开关 ----

class FakeDesign:
    def __init__(self, rows):
        self.rows = {r["_id"]: r for r in rows}

    def table(self, name):
        return self.rows if name == "training_event" else {}

    def row(self, name, rid):
        return self.table(name).get(int(rid))


def hist(te, book, chapter, start, end, **kw):
    return row(te, _book=book, _chapter=chapter, _dateStart=start, _dateEnd=end, _weekday="1,2,3,4,5,6,7", **kw)


HIST_ROWS = [
    hist(10, 3, 5, "202008131100", "202009031100"), hist(11, 3, 5, "202008141500", "202009031100"), hist(12, 3, 5, "202008161500", "202009031100"),   # 逐日放关：+0、+1、+3 天
    hist(20, 3, 9, "202012241100", "202012242359"), hist(21, 3, 9, "202104151100", "202104302359"),                                                    # 同一章隔了四个月：两次活动
    hist(30, 2, 1, "202306011100", "202306020559"), hist(31, 2, 2, "202306020600", "202306030559"),                                                     # 大乱闘第 0 周
    hist(32, 2, 11, "202306081100", "202306090559"),                                                                                                    # 第 1 周
    hist(33, 2, 113, "202204010000", "202204020559"),                                                                                                   # 周数落在范围外的单日章节：当活动
    row(40, _dateStart="201901010600", _dateEnd="203012310600"),                                                                                         # 2030 年才结束：不算历史
    row(41),
]
OPEN = {"3-5": "2026-11-10"}


@pytest.fixture
def historic(monkeypatch):
    from server.services import schedule
    monkeypatch.setattr(TE, "HISTORIC_BEFORE", "203001010000")
    OPEN.clear()
    OPEN["3-5"] = "2026-11-10"
    monkeypatch.setattr(schedule, "config", lambda: {"training_event": dict(OPEN)})
    return FakeDesign(HIST_ROWS)


def test_the_historic_cutoff_is_the_same_in_the_design_patch_and_the_server():
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "design", "training_event_open.py")
    spec = importlib.util.spec_from_file_location("te_open", path)
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    assert patch.HISTORIC_BEFORE == "203001010000"
    assert patch.convert([hist(1, 3, 1, "202008131100", "202009031100"), row(2, _dateStart="201901010600", _dateEnd="203012310600")]) == 1
    texts = [{"_id": 100060018, "_text": "{0}~{1}期間限定"}, {"_id": 7, "_text": "{0}~{1}"}]
    assert patch.undate(texts) == 1 and [r["_text"] for r in texts] == ["期間限定", "{0}~{1}"]      # 日期窗清空了，不清会显示 01/01~01/01
    assert patch.undate(texts) == 0


def test_catalog_splits_history_into_brawl_weeks_and_activity_runs(historic):
    cat = TE.catalog(historic)
    assert {w: sorted(ids) for w, ids in cat.brawl.items()} == {0: [30, 31], 1: [32], 2: [], 3: [], 4: []}
    assert sorted(cat.activities) == ["2-113", "3-5", "3-9", "3-9#2"]
    assert cat.activities["3-5"]["rows"] == {10: 0, 11: 1, 12: 3}
    assert cat.activities["3-9"]["rows"] == {20: 0} and cat.activities["3-9#2"]["rows"] == {21: 0}
    assert (cat.activities["3-5"]["start"], cat.activities["3-5"]["end"]) == ("2020-08-13", "2020-09-03")
    assert TE.catalog(historic) is cat                                               # 每份设计表只算一次


def test_brawl_week_turns_over_every_thursday_and_cycles_through_five_weeks():
    from datetime import date
    assert [TE.brawl_week(date(2023, 6, d)) for d in (1, 7, 8, 14, 15)] == [0, 0, 1, 1, 2]
    assert TE.brawl_week(date(2023, 7, 6)) == 0
    assert TE.brawl_week(date(2023, 5, 31)) == 4                                     # 开始日之前往回数也一样循环


def test_open_rows_has_this_weeks_brawl_and_the_chosen_activities_from_their_open_day(historic):
    from datetime import date
    assert TE.open_rows(historic, date(2023, 6, 1), {}) == {30, 31}
    assert TE.open_rows(historic, date(2023, 6, 8), {}) == {32}
    chosen = {"3-5": "2026-11-25", "3-9#2": "2026-11-20", "nope": "2026-11-25"}
    assert TE.open_rows(historic, date(2026, 11, 24), chosen) == {21} | set(TE.catalog(historic).brawl[TE.brawl_week(date(2026, 11, 24))])
    assert {10, 21} <= TE.open_rows(historic, date(2026, 11, 25), chosen) and 11 not in TE.open_rows(historic, date(2026, 11, 25), chosen)
    assert 11 in TE.open_rows(historic, date(2026, 11, 26), chosen) and 12 not in TE.open_rows(historic, date(2026, 11, 27), chosen)
    assert 12 in TE.open_rows(historic, date(2026, 11, 28), chosen)


def refused_on(design, te, s=None, now=NOW_TS):
    try:
        TE.startable(design, s or stage_state(), te, now)
    except TE.Refused:
        return True
    return False


def test_a_historic_stage_is_startable_only_while_it_is_open_and_ignores_its_old_window(historic):
    assert not refused_on(historic, 10) and refused_on(historic, 20)               # 选了的活动能进，没选的不能
    assert refused_on(historic, 30)                                                  # 不是当周的大乱闘（2026-11-20 是第几周由日期定，这里的假表只有第 0、1 周）
    assert not refused_on(historic, 41) and not refused_on(historic, 40)            # 非历史关卡照旧


def test_hidden_data_gives_every_open_stage_a_past_instant_and_sync_data_sends_it(historic):
    hidden = TE.hidden_data(historic, NOW_TS)
    assert {10, 11, 12} <= set(hidden) and set(hidden.values()) == {TE.HIDDEN_AT}
    assert TE.sync_data({}, {10: 5})["hidden"] == {"10": 5}


def test_sync_remembers_what_it_sent_and_new_day_pushes_only_the_difference(historic):
    from server.core.events import Events
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(NOW), {}, design=historic)
    [reply] = router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[1]], u64=[[7]]))
    assert {"10", "11", "12"} <= set(json.loads(reply.strs[0][0])["hidden"])
    ctx.commit()
    assert {10, 11, 12} <= set(ctx.session["_te_hidden"])
    events = Events()
    N.subscribe(events)
    OPEN.clear()
    OPEN["3-9#2"] = "2026-11-20"                                                      # 管理页关了第一期、开了另一期（fixture 在测试后恢复）
    ctx2 = Ctx(FixedClock(NOW), ctx.session, design=historic, events=events)
    ctx2.emit("new_day", day="2026-11-20", previous="2026-11-19")
    pushed = [(o.u32[0][0], tuple(o.u32[1])) for o in ctx2.out]
    assert (22, (0, 21, TE.HIDDEN_AT)) in pushed and (23, (0, 10)) in pushed and (23, (0, 11)) in pushed and (23, (0, 12)) in pushed
    ctx2.emit("new_day", day="2026-11-20", previous="2026-11-19")
    assert len(ctx2.out) == len(pushed)                                               # 已经推过的不再推（工作副本里记着）


def test_new_day_before_the_session_has_synced_pushes_nothing(historic):
    from server.core.events import Events
    events = Events()
    N.subscribe(events)
    ctx = Ctx(FixedClock(NOW), {}, design=historic, events=events)
    ctx.emit("new_day", day="2026-11-20", previous=None)
    assert ctx.out == []


def test_a_stage_battle_takes_its_lineup_from_the_stage_file(monkeypatch):
    monkeypatch.setattr(TE.DB, "rules", lambda path: {"70": {"enemies": [[5, 2]], "lv": 9}, "71": {"enemies": [[5, 1]], "lv": 3}} if path == TE.DB.STAGES else {})
    TABLES["training_event"].update({41: row(41, _type=1, _action=70, _newDesc=5), 42: row(42, _type=1, _trigger=901, _action=0, _newDesc=0)})
    TABLES["trigger"][901] = {"_aBattleMobGroup": 71, "_aBattleScene": 118}
    TABLES["text_jp"] = {5: {"_text": "※このバトルはBCで復活できません"}}
    TABLES["role"], TABLES["mob_group"] = {5: {"_spd": 10, "_hp": 30, "_commonAtk": 6}}, {70: {"_mobClass": 2, "_deployment": 3, "_nextMobGroup": 71}, 71: {"_deployment": 0, "_combatState": 3}}
    plain, triggered = (TE.battle_spec(D, D.row("training_event", te)) for te in (41, 42))
    assert (plain["roles"], plain["uids"], plain["lv"], plain["group"], plain["cls"], plain["scene"]) == ([5, 5], ["stage-41", "stage-41-1"], 9, 70, 2, 1)
    assert (plain["source"], plain["te"], plain["trigger_id"]) == ("training", 41, 0)
    assert (triggered["group"], triggered["scene"], triggered["trigger_id"]) == (71, 118, 901)
    assert [one["group"] for one in plain["next"]] == [71] and triggered["next"] == [] and (plain["continue"], triggered["continue"]) == (False, True)
    assert (plain["deployment"], triggered["deployment"]) == (3, 1)
