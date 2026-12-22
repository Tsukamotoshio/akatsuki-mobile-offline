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
from server.ids import C_BACKPACK, C_ENERGY, C_TRAINING_EVENT, S_TRAINING_EVENT  # noqa: E402
from server.modules import training_event as N                    # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services import training_event as TE                  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=JST)                     # 周五（日曜 = 1 → 金曜 = 6）
NOW_TS = NOW.timestamp()
KEY = 8018


def row(te, **kw):
    r = {"_id": te, "_book": 1, "_chapter": 1, "_chapterStr": 0, "_type": 1, "_quest": 0, "_trigger": 0, "_action": 5001, "_ap": 5, "_dailyTimes": -1, "_cStage": 0, "_cTrigger": 0, "_weekday": "",
         "_dateStart": "", "_dateEnd": "", "_dateTimeZone": 9, "_consumItem": 0, "_closeRush": False, "_stageAchv": [0, 0, 0], "_rushGift": 0, "_rewardExp": 0}
    r.update(kw)
    return r


ITEMS_OFF = {"_cItem%d%s" % (n, k): 0 for n in (1, 2, 3) for k in ("Id", "Cmp", "Val", "Backpack")}
TABLES = {
    "training_event": {r["_id"]: r for r in (
        row(1), row(2, _cStage=1), row(3, _weekday="6"), row(4, _weekday="2,3"), row(5, _dailyTimes=2),
        row(6, _dateStart="202611200000", _dateEnd="202611201159"), row(7, _dateStart="202611201200", _dateEnd="202611210600"),
        row(8, _quest=10), row(9, _cTrigger=900), row(10, _ap=0, _consumItem=KEY), row(11, _ap=50),
        row(12, _book=2, _weekday="6", _dateStart="202611200600", _dateEnd="202611210559"))},
    "quest": {10: {"_id": 10, "_stepCount": 1, "_triggerOnQualify": 0, "_triggerOnBrowse": 0, "_triggerOnReward": 0, "_stepTriggersOnCheck": [0] * 20}},
    "trigger": {900: {**ITEMS_OFF, "_cItemEnabled": True, "_cItem1Id": KEY, "_cItem1Cmp": 1, "_cItem1Val": 1, "_id": 900}},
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


def call(session, rid=7, enter=lambda: None, tutorial=lambda: None):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(NOW), session, design=D, legacy={"training_enter": enter, "training_tutorial": tutorial})
    return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[1]], u64=[[rid]]))


def test_sync_route_replies_with_the_request_id_the_server_time_and_the_five_dictionaries():
    s = {"training_cleared": {"5": 1}, "qb_entrance": {"6": 3}}
    [out] = call(s)
    assert out.index == C_TRAINING_EVENT and out.u32 == ((17,), (0, int(NOW_TS) + 9 * 3600)) and out.u64 == ((7,),)
    assert json.loads(out.strs[0][0]) == {"hidden": {}, "reward": {"5": 1}, "reset": {}, "entrance": {"6": 3}, "purchase": {}}


def test_sync_route_lets_the_old_code_settle_first_and_sees_what_it_changed():
    def enter():
        s["qb_entrance"] = {}                      # 旧代码每日复位直接改会话状态；应答要是复位之后的
    s = {"qb_entrance": {"6": 3}}
    [out] = call(s, enter=enter)
    assert json.loads(out.strs[0][0])["entrance"] == {}


def test_a_failing_tutorial_trigger_does_not_swallow_the_sync_reply():
    def broken():
        raise RuntimeError("教学点火出错")
    out = call({}, tutorial=broken)
    assert [o.u32[0] for o in out] == [(17,)]


def test_tutorial_runs_after_the_reply_is_queued():
    ran = []
    out = call({}, tutorial=lambda: ran.append(1))
    assert ran == [1] and len(out) == 1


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


def execute(session, te, calls=None):
    router = Router()
    N.register(router)
    calls = calls if calls is not None else []
    legacy = {"training_enter": lambda: calls.append("enter"), "training_tutorial": lambda: None,
              "training_prepare": lambda t: calls.append(("prepare", t)), "training_run": lambda t: calls.append(("run", t))}
    ctx = Ctx(FixedClock(NOW), session, design=D, legacy=legacy)
    return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[2], [te]], u64=[[9]]))


def test_execute_updates_ap_then_replies_zero_and_the_stage_and_runs_the_old_code_around_it():
    s = stage_state()
    calls = []
    out = execute(s, 1, calls)
    assert [o.index for o in out] == [C_ENERGY, C_TRAINING_EVENT]
    assert out[1].u32 == ((18,), (0, 1, 1, 0)) and out[1].u64 == ((9,),)             # [错误码, 关卡, 今天的进入次数, 通关标记]
    assert calls == ["enter", ("prepare", 1), ("run", 1)] and s["qb_entrance"] == {"1": 1}
    assert EN.get(s, EN.Rules(D), EN.ACTION, NOW_TS) == 35


def test_execute_with_an_entry_item_replies_and_pushes_the_backpack_change_through_a_real_work_copy():
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    calls = []
    out = execute(s, 10, calls)
    assert [o.index for o in out] == [C_BACKPACK, C_TRAINING_EVENT]            # AP 为 0 的关没有 AP 更新
    assert out[1].u32 == ((18,), (0, 10, 1, 0)) and s["items"][str(KEY)]["a"] == 1 and s["qb_entrance"] == {"10": 1}
    assert calls == ["enter", ("prepare", 10), ("run", 10)]


def test_the_old_code_is_only_started_after_everything_that_can_fail_has_worked(monkeypatch):
    def broken(*args):
        raise RuntimeError("拼背包推送出错")
    monkeypatch.setattr(N.B, "change_rpcs", broken)
    s = stage_state(items={str(KEY): {"slot": 1, "a": 2}})
    calls = []
    assert execute(s, 10, calls) == []                                          # 路由出错：不应答、不提交
    assert calls == ["enter"] and s["items"][str(KEY)]["a"] == 2 and "qb_entrance" not in s


def test_execute_failure_replies_the_error_changes_nothing_and_starts_nothing():
    s = stage_state()
    calls = []
    out = execute(s, 2, calls)                                                  # 前置关卡没通关
    assert [o.u32 for o in out] == [((18,), (18,))] and out[0].u64 == ((9,),)
    assert calls == ["enter"] and "qb_entrance" not in s and not s["energies"]
    assert [o.u32 for o in execute(stage_state(), 11)] == [((18,), (18,))]      # AP 不够


def fake_modules(monkeypatch, original):
    import types
    gifts = []
    persisted = []
    logs, old_rush = [], []
    monkeypatch.setitem(sys.modules, "training", types.SimpleNamespace(
        after_battle=original, _grant_stage_rewards=lambda conn, srow: old_rush.append(srow["_id"]), _log=logs.append,
        stage=lambda tid: {"_id": int(tid), "old": 1} if int(tid) in (1003, 35) else None))
    monkeypatch.setitem(sys.modules, "quests", types.SimpleNamespace(persist=lambda conn: persisted.append(1)))
    monkeypatch.setitem(sys.modules, "rewards", types.SimpleNamespace(
        result_summary=lambda res: "摘要", grant_result=lambda conn, res, tag="": gifts.append((res, tag))))
    return gifts, persisted, old_rush


class Conn:
    def __init__(self, state):
        self.state = state


def finish(conn, tid):
    """旧收尾：匹配上进行中的那一关才有返回，匹配上会把 quickbattle 清掉。"""
    qb = conn.state.get("quickbattle")
    if not qb or int(qb.get("trigger") or 0) != tid:
        return []
    conn.state.pop("quickbattle")
    return [(1, 2)]


def test_bridge_hook_marks_the_stage_cleared_when_the_old_finish_matched_and_gives_the_first_clear_gift_only_to_quest_less_stages(monkeypatch):
    from server import legacy_bridge as LB
    TABLES["training_event"][21] = row(21, _clearGift=3001)                          # 没有任务、没有触发器的战斗关
    TABLES["training_event"][22] = row(22, _quest=10, _clearGift=3002)               # 有任务的关：初回奖励归任务的报酬触发器
    TABLES["giftbox"] = {3001: {"_typeData": [1], "_pidData": [16], "_amountData": [7], "_id": 3001}}     # 手游的关卡礼盒只在设计表里
    TABLES["itemdrop"] = {}
    gifts, persisted, _ = fake_modules(monkeypatch, finish)
    LB.install_training(D)
    import training
    conn = Conn({"quickbattle": {"te": 21, "trigger": 0}})
    assert training.after_battle(conn, 5) == [] and "training_cleared" not in conn.state     # 别的战斗：不记
    assert training.after_battle(conn, 0) == [(1, 2)] and conn.state["training_cleared"] == {"21": 1}
    assert [(g[0]["currency"], g[1]) for g in gifts] == [({16: 7}, "训练初回通关")] and persisted == [1]                   # 触发器是 0 也记；第一次发初回奖励
    conn.state["quickbattle"] = {"te": 21, "trigger": 0}
    training.after_battle(conn, 0)
    assert len(gifts) == 1                                                                   # 打第二次：已通关，不再发初回奖励
    conn2 = Conn({"quickbattle": {"te": 22, "trigger": 0}})
    training.after_battle(conn2, 0)
    assert len(gifts) == 1 and conn2.state["training_cleared"] == {"22": 1}                  # 有任务的关不在这里发


def test_a_failing_first_clear_gift_still_marks_the_stage_cleared_so_a_replay_cannot_give_it_twice(monkeypatch):
    from server import legacy_bridge as LB
    TABLES["training_event"][36] = row(36, _clearGift=3001)
    TABLES["giftbox"] = {3001: {"_typeData": [1], "_pidData": [16], "_amountData": [7], "_id": 3001}}
    TABLES["itemdrop"] = {}
    _, persisted, _ = fake_modules(monkeypatch, finish)

    def broken(conn, res, tag=""):
        raise RuntimeError("发奖出错")
    sys.modules["rewards"].grant_result = broken
    LB.install_training(D)
    import training
    conn = Conn({"quickbattle": {"te": 36, "trigger": 0}})
    assert training.after_battle(conn, 0) == [(1, 2)]                                        # 异常不外冒（外层会静默吞掉，后面的结算就没了）
    assert conn.state["training_cleared"] == {"36": 1} and persisted == [1]


def test_bridge_grants_the_rush_gift_from_the_design_table_and_falls_back_to_the_old_one(monkeypatch):
    from server import legacy_bridge as LB
    TABLES["giftbox"] = {3003: {"_typeData": [1], "_pidData": [16], "_amountData": [9], "_id": 3003}}
    TABLES["itemdrop"] = {}
    gifts, _, old_rush = fake_modules(monkeypatch, finish)
    LB.install_training(D)
    import training
    training._grant_stage_rewards(Conn({}), {"_id": 31, "_rushGift": 3003})
    assert [(g[0]["currency"], g[1]) for g in gifts] == [({16: 9}, "训练礼盒3003")] and old_rush == []
    training._grant_stage_rewards(Conn({}), {"_id": 32, "_rushGift": 9999})                  # 设计表里没有：交给旧实现（它还有 _rewardType 数组可退）
    training._grant_stage_rewards(Conn({}), {"_id": 33, "_rushGift": 0})
    assert len(gifts) == 1 and old_rush == [32, 33]


def test_bridge_falls_back_to_the_design_table_for_stages_the_old_table_lacks(monkeypatch):
    from server import legacy_bridge as LB
    TABLES["training_event"][34] = row(34, _rewardExp=100)
    fake_modules(monkeypatch, finish)
    LB.install_training(D)
    import training
    TABLES["training_event"][35] = row(35, _rewardExp=7)
    assert training.stage(1003) == {"_id": 1003, "old": 1}                                   # 设计表没有、旧表有：用旧表
    assert training.stage("34")["_rewardExp"] == 100 and training.stage(99999) is None       # 旧表没有：用设计表；都没有还是 None
    assert training.stage(35)["_rewardExp"] == 7 and "old" not in training.stage(35)         # 两边都有：设计表优先（旧表是 PC 版的，同号可能不同）


def test_a_battle_starting_without_the_stage_marker_throws_the_abandoned_stage_away(monkeypatch):
    import types
    from server import legacy_bridge as LB
    import rpc_ids as R
    pushes = []

    class C:
        new_opening = False
        state = {"quickbattle": {"te": 21, "trigger": 0}}

        def push(self, index, **kw):
            pushes.append((index, kw))
    fake_battle = types.SimpleNamespace(push_start_battle=lambda conn: pushes.append("201 StartBattle") or "done")
    monkeypatch.setitem(sys.modules, "battle", fake_battle)
    LB.install_battle_start()
    conn = C()
    assert fake_battle.push_start_battle(conn) == "done"                                     # 别的战斗（没标记）：丢掉放弃的那一关
    assert pushes == [(R.C_BATTLE, {"uint32": [[229], []], "sint32": [[1]], "strings": [[]]}), "201 StartBattle"]      # 229 [1] 在前：_isRoomMaker = 真
    assert "quickbattle" not in conn.state
    conn.state.update({"quickbattle": {"te": 21, "trigger": 0}, "quickbattle_armed": True})
    fake_battle.push_start_battle(conn)                                                      # 这一关自己的战斗（有标记）：保留
    assert conn.state["quickbattle"] == {"te": 21, "trigger": 0} and "quickbattle_armed" not in conn.state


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


def test_execute_on_a_chest_stage_that_has_a_quest_goes_through_the_old_code_like_a_battle_stage():
    TABLES["training_event"][26] = row(26, _type=2, _quest=10, _ap=0)
    s = stage_state()
    calls = []
    out = execute(s, 26, calls)
    assert out[-1].u32 == ((18,), (0, 26, 1, 0))                                             # 通关标记 0：任务由旧代码接、完成
    assert calls == ["enter", ("prepare", 26), ("run", 26)] and "training_cleared" not in s


def test_execute_on_a_chest_stage_replies_cleared_and_never_starts_the_old_battle_code():
    TABLES["giftbox"] = {5003: {"_typeData": [1], "_pidData": [16], "_amountData": [50], "_id": 5003}}
    TABLES["itemdrop"] = {}
    TABLES["training_event"][25] = row(25, _type=2, _ap=0, _rushGift=5003, _clearGift=0)
    s = stage_state()
    calls = []
    out = execute(s, 25, calls)
    assert [o.u32[0] for o in out] == [(513,), (18,)] and out[-1].u32 == ((18,), (0, 25, 1, 1))      # 货币更新、应答 [0, 关卡, 次数, 通关标记 1]
    assert calls == ["enter"] and s["training_cleared"] == {"25": 1} and s["currencies"]["16"] == [50, 0]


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
    legacy = {"training_enter": lambda: calls.append("enter"), "training_rushed": lambda *a: calls.append(("rushed",) + a)}
    ctx = Ctx(FixedClock(NOW), session, design=D, legacy=legacy)
    return router.dispatch(ctx, Rpc.make(S_TRAINING_EVENT, u32=[[4], [te, times]], u64=[[9]]))


def test_rush_route_replies_the_five_ints_and_the_gift_json_then_asks_the_old_code_for_exp_and_counters():
    s = rush_setup()
    calls = []
    out = rush_route(s, 40, 2, calls)
    assert [o.index for o in out][-1] == C_TRAINING_EVENT and out[-1].u32 == ((20,), (0, 40, 100, 3, 0)) and out[-1].u64 == ((9,),)
    assert json.loads(out[-1].strs[0][0]) == {"currency": {"16": 200}, "item": {}, "role": {}}      # 三个键都要有，客户端的报告界面不认缺键
    assert calls == ["enter", ("rushed", 40, 2, 100)] and s["qb_entrance"] == {"40": 3}


def test_rush_route_replies_the_error_and_changes_nothing_when_refused():
    s = rush_setup(_closeRush=True)
    calls = []
    out = rush_route(s, 40, 1, calls)
    assert [o.u32 for o in out] == [((20,), (20,))] and out[0].u64 == ((9,),)
    assert calls == ["enter"] and s["qb_entrance"] == {"40": 1} and s["items"][str(TE.RUSH_ITEM)]["a"] == 5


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
    ctx = Ctx(FixedClock(NOW), {}, design=historic, legacy={"training_enter": lambda: None, "training_tutorial": lambda: None})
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
    import types
    from server import legacy_bridge as LB
    ran = []
    for name in ("design", "quests", "training"):
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(trigger=lambda tid: {"_aBattleMobGroup": 71, "_aBattleScene": 118} if tid else None))
    monkeypatch.setitem(sys.modules, "battle", types.SimpleNamespace(BATTLE_SCENE_ID=1, run_auto_battle=lambda conn, spec: ran.append((spec, conn.state.get("quickbattle_armed")))))
    monkeypatch.setattr(LB.DB, "rules", lambda path: {"70": {"enemies": [[5, 2]], "lv": 9}, "71": {"enemies": [[5, 1]], "lv": 3}} if path == LB.DB.STAGES else {})
    TABLES["training_event"].update({41: row(41, _type=1, _action=70, _newDesc=5), 42: row(42, _type=1, _trigger=900, _action=0, _newDesc=0)})
    TABLES["text_jp"] = {5: {"_text": "※このバトルはBCで復活できません"}}
    TABLES["role"], TABLES["mob_group"] = {5: {"_spd": 10, "_hp": 30, "_commonAtk": 6}}, {70: {"_mobClass": 2, "_deployment": 3, "_nextMobGroup": 71}, 71: {"_deployment": 0, "_combatState": 3}}
    conn = LB.LegacyConn.__new__(LB.LegacyConn)
    conn.state, conn.design = {}, D
    conn._training_run(41)
    conn._training_run(42)
    (plain, armed), (triggered, _) = ran
    assert (plain["roles"], plain["uids"], plain["lv"], plain["group"], plain["cls"], plain["scene"]) == ([5, 5], ["stage-41", "stage-41-1"], 9, 70, 2, 1)
    assert plain["source"] == "training" and plain["trigger_id"] == 0 and armed and "quickbattle_armed" not in conn.state
    assert (triggered["group"], triggered["scene"], triggered["trigger_id"]) == (71, 118, 900)
    assert [one["group"] for one in plain["next"]] == [71] and triggered["next"] == [] and (plain["continue"], triggered["continue"]) == (False, True)
    assert (plain["deployment"], triggered["deployment"]) == (3, 1)
