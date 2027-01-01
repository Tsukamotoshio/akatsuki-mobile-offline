"""扭蛋的卡池清单和同步数据（services/gacha_pools、modules/gacha 的 5 / 12 / 3 / 25）。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import JST, FixedClock                      # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_GACHA, S_GACHA                            # noqa: E402
from server.modules import gacha as N                              # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import gacha_pools as GP                      # noqa: E402
from server.services import schedule                               # noqa: E402

NOW = datetime(2026, 11, 17, 12, 0, tzinfo=JST)
NOW_TEXT = "202611171200"


def box(i, start="201501010000", end="205001010000", unlock=0, limit=0, last_one=0, reset=0):
    return {"_id": i, "_boxType": 0, "_startTime": start, "_endTime": end, "_unlockNotify": unlock, "_boxLimited": limit, "_lastOne": last_one, "resetCost": reset}


def quest_trigger(tid, qid):
    return {"_id": tid, "_cQuestEnabled": True, "_cQuestId": qid, "_cQuestCtype": 1, "_cQuestStatus": 4, "_cQuestStep": 0}


@pytest.fixture(autouse=True)
def no_monthly_boxes(monkeypatch):
    monkeypatch.setattr(schedule, "_campaigns", lambda: {"gacha": {}})


TABLES = {
    "gacha_box": {b["_id"]: b for b in (
        box(1, limit=1),                                                   # 教学池：抽一次就没了
        box(11, limit=30, last_one=5804),                                  # 故事池，无解锁条件，抽空后还要领最后一个奖
        box(12, unlock=910206, limit=40, last_one=1),                      # 故事池，要完成任务 206
        box(31),                                                           # 常驻
        box(30464, "202306010600", "202307010559", limit=55),              # 限定 BOX（过期、没选中）
        box(30471, "202306151100", "202306281100"),                        # 限定，选中的
        box(30500, "203001010000", "203512312359"),                        # 还没开始
        box(30600, reset=500, limit=10))},                                 # 能重置：抽空后留着
    "gacha": {101: {"_id": 101, "_gachaLocked": 1, "_unlockNotify": 910206}, 102: {"_id": 102, "_gachaLocked": 1, "_unlockNotify": 910307},
              103: {"_id": 103, "_gachaLocked": 0, "_unlockNotify": 0}},
    "trigger": {910206: quest_trigger(910206, 206), 910307: quest_trigger(910307, 307)},
    "quest": {206: {"_id": 206, "_triggerOnQualify": 0}, 307: {"_id": 307, "_triggerOnQualify": 0}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


D = Design()


@pytest.fixture(autouse=True)
def selected_limited(monkeypatch):
    monkeypatch.setattr(schedule, "config", lambda: {"gacha_limited": [30471], "event_dungeon": [], "training_event": [], "campaign": []})


def ids(s, now=NOW_TEXT):
    return GP.valid_ids(D, s, now, NOW.date())


def test_valid_ids_window_limited_unlock_and_drained_rules():
    assert ids({}) == [1, 11, 31, 30471, 30600]                                         # 选中的限定池不看时间窗；30464 没选中；12 没解锁；30500 还没开
    assert ids({}, "202306200000") == [1, 11, 31, 30471, 30600]
    assert ids({"quests": {"206": {"status": 4}}}) == [1, 11, 12, 31, 30471, 30600]
    assert ids({"quests": {"206": {"status": 3}}}) == [1, 11, 31, 30471, 30600]
    full = {"gacha_draws": {"1": 1, "11": 30, "30600": 10}}
    assert ids(full) == [11, 31, 30471, 30600]                                                 # 只有没 lastOne、不能重置的 BOX 池抽满才消失


def test_unlocks_follow_the_trigger_conditions():
    s = {"quests": {"206": {"status": 4}}}
    assert GP.unlocked_boxes(D, s) == [12] and GP.unlocked_rows(D, s) == [101]
    assert GP.unlocked_boxes(D, {}) == [] and GP.unlocked_rows(D, {}) == []


def test_data_json_has_the_client_shapes():
    out = json.loads(GP.data_json(D, {"roles_owned": [5, 3], "gacha_draws": {"11": 4, "1": 0}}))
    assert out == {"unlock": [], "ever": [3, 5], "box_limited": {"11": 4}, "unlock_box": [], "daily_gacha": [], "progress_times": {}}
    assert json.loads(GP.data_json(D, {"gacha_daily": [30471, 30374]}))["daily_gacha"] == [30374, 30471]
    assert isinstance(json.loads(GP.data_json(D, {}))["progress_times"], dict)         # 字典，不是列表：给 [] 客户端解析失败


def test_history_and_times_record():
    s = {"gacha_role_draws": {"11": {"201": 2, "202": 1, "203": 0}, "12": {}}, "gacha_draws": {"11": 3, "12": 0}}
    assert json.loads(GP.history_json(D, s)) == {"box_id": {"11": {"gacha_id": {"0": {"total": 3, "role_id": {
        "201": {"role_id": 201, "amount": 2}, "202": {"role_id": 202, "amount": 1}}}}}}}
    assert json.loads(GP.history_json(D, {})) == {"box_id": {}}
    assert json.loads(GP.times_record_json(s)) == {"times_record_list": {"11": {"times": 3}}}


def test_probability_pools_send_no_history_so_drawn_roles_stay_listed(monkeypatch):
    monkeypatch.setitem(TABLES["gacha_box"][31], "_boxType", GP.PROBABILITY)
    sent = json.loads(GP.history_json(D, {"gacha_role_draws": {"31": {"201": 2}, "11": {"201": 1}, "99999": {"201": 1}}}))
    assert set(sent["box_id"]) == {"11"}


def call(session, cmd, at=NOW):
    router = Router()
    N.register(router)
    return router.dispatch(Ctx(FixedClock(at), session, design=D), Rpc.make(S_GACHA, u32=[[cmd], [0]]))


def test_routes_reply_in_the_client_shapes():
    s = {"roles_owned": [1], "gacha_draws": {"11": 2}, "quests": {"206": {"status": 4}}}
    out = call(s, N.VALID_IDS)
    assert out[0].index == C_GACHA and out[0].u32 == ((6,), (0, 1, 11, 12, 31, 30471, 30600))
    out = call(s, N.DATA)
    assert out[0].u32 == ((13,), (0, 1)) and json.loads(out[0].strs[0][0])["unlock_box"] == [12]
    assert call(s, N.HISTORY)[0].u32 == ((4,), (0, 1)) and call(s, N.TIMES_RECORD)[0].u32 == ((26,), (0, 1))
    assert json.loads(call(s, N.TIMES_RECORD)[0].strs[0][0]) == {"times_record_list": {"11": {"times": 2}}}
    later = call(s, N.VALID_IDS, at=NOW + timedelta(days=-1))
    assert later[0].u32[1][0] == 0 and 31 in later[0].u32[1]
    assert s == {"roles_owned": [1], "gacha_draws": {"11": 2}, "quests": {"206": {"status": 4}}}       # 只读，不改存档


def test_a_closed_limited_box_starts_full_the_next_time_it_opens(monkeypatch):
    used = {"gacha_draws": {"30464": 55, "30600": 3, "1": 1}, "gacha_role_draws": {"30464": {"5": 1}}, "gacha_box_taken": {"30464": {"1,5": 1}, "30600": {"1,5": 3}}, "gacha_last_one": [30464, 11]}
    session = json.loads(json.dumps(used))
    call(session, N.VALID_IDS)
    assert session["gacha_draws"] == {"30600": 3, "1": 1} and session["gacha_role_draws"] == {} and session["gacha_last_one"] == [11]
    monkeypatch.setattr(schedule, "config", lambda: {"gacha_limited": [30464], "event_dungeon": [], "training_event": [], "campaign": []})
    assert GP.stale_boxes(D, used, NOW.date()) == []                                                     # 开着的不动
    assert GP.stale_boxes(D, {"gacha_draws": {"30464": 30}}, NOW.date()) == [30464]                      # 有次数没有箱子记录：还不是 BOX 时抽的


def test_a_monthly_box_is_open_without_being_chosen_and_starts_over_next_month(monkeypatch):
    monkeypatch.setattr(schedule, "_campaigns", lambda: {"gacha": {"30464": [11, 12]}})
    used = {"gacha_draws": {"30464": 55}, "gacha_box_taken": {"30464": {"1,5": 1}}, "gacha_box_season": {"30464": "2026-11"}}
    assert GP.stale_boxes(D, used, NOW.date()) == [] and 30464 not in GP.valid_ids(D, used, NOW_TEXT, NOW.date())          # 这个月的抽完了
    assert GP.stale_boxes(D, used, NOW.date() + timedelta(days=20)) == [30464]
    call(used, N.VALID_IDS, at=NOW + timedelta(days=20))
    assert used["gacha_draws"] == used["gacha_box_season"] == {} and 30464 in GP.valid_ids(D, used, NOW_TEXT, NOW.date())
    assert 30464 not in GP.valid_ids(D, used, NOW_TEXT, NOW.date() + timedelta(days=60))


def test_pools_a_finished_quest_opens_are_announced(monkeypatch):
    monkeypatch.setattr(GP, "unlocked_rows", lambda design, s: [1, 2] if s.get("quests") else [1])
    monkeypatch.setattr(GP, "unlocked_boxes", lambda design, s: [30] if s.get("quests") else [])
    for finished, sent in (([], []), ([5], [((11,), (0, 2)), ((14,), (0, 30))])):
        ctx = Ctx(None, {})
        ctx.put("quests", {"5": {"status": 4}})
        N.quests_moved(ctx, finished)
        assert [m.u32 for m in ctx.out] == sent
