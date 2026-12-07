"""活动副本列表（services/event_dungeon、modules/event_dungeon）：候选、今天开哪些、列表 JSON、路由。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_EVENT_DUNGEON, S_EVENT_DUNGEON            # noqa: E402
from server.modules import event_dungeon as N                     # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import event_dungeon as ED                   # noqa: E402
from server.services import schedule                               # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 24, 21, 0, tzinfo=JST)                   # 周二（cron 星期 3），业务日 11-24，离换日还有 9 小时


def ev(eid, inst, limit="-1", sort=99):
    return {"_id": eid, "_instanceId": inst, "_passLimit": limit, "_bannerSortOrder": sort, "_banner2": 0}


def cron(eid, op, wday="", ymd=("", "", "")):
    return {"_action": 3, "_intargs": [eid, op, 0, 0], "_wday": wday, "_year": ymd[0], "_month": ymd[1], "_day": ymd[2]}


TABLES = {
    "event_dungeon": {r["_id"]: r for r in (ev(1, 2), ev(101, 101), ev(1001, 1001, "-1,-1,-1"), ev(1003, 1003, "1"), ev(1004, 1004, "1", sort=50),
                                             ev(1006, 1006, "2"), ev(1007, 1007))},
    "dgn_instance_info": {i: {"_id": i, "_instNameId": 600000 + i} for i in (2, 101, 1001, 1003, 1004, 1006, 1007)},
    "text_jp": {600002: "クロスベル市ジオフロント", 600101: "ジオフロント-訓練場", 601001: "執行者の栄光", 601003: "経験値みっしぃ(LE)の秘境",
                601004: "覚醒用みっしぃ(LE)の秘境", 601006: "白の姫救出大作戦", 601007: ">////<\n=*.*="},
    "cron": dict(enumerate((cron(101, 24, "1,2,3,4,5,6,7"), cron(1003, 24, "1,2,5"), cron(1004, 24, "1,3,6"),
                            cron(1001, 17, ymd=("2019", "10", "24")), cron(1001, 24, ymd=("2019", "11", "1")), cron(1003, 17, ymd=("2019", "11", "7"))))),
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        if name == "text_jp":
            return {"_text": TABLES["text_jp"][rid]} if rid in TABLES["text_jp"] else None
        return self.table(name).get(int(rid))


D = Design()


@pytest.fixture(autouse=True)
def chosen(monkeypatch):
    picked = {"event_dungeon": [1001]}
    monkeypatch.setattr(schedule, "config", lambda: {**schedule.DEFAULTS, **picked})
    return picked


def test_candidates_are_named_one_off_events_only():
    assert [(r["_id"], name) for r, name in ED.candidates(D)] == [(1001, "執行者の栄光"), (1006, "白の姫救出大作戦")]   # 1 是主线、101 / 1003 / 1004 按星期、1007 是占位名字


def test_listed_has_todays_rotation_and_the_chosen_events_sorted_by_banner_order(chosen):
    assert [r["_id"] for r in ED.listed(D, date(2026, 11, 24))] == [1004, 101, 1001]                  # 周二：1004 开、1003 不开；1004 的 _bannerSortOrder 小，排前面
    chosen["event_dungeon"] = []
    assert [r["_id"] for r in ED.listed(D, date(2026, 11, 23))] == [101, 1003]                          # 周一（排序号相同按副本号）


def test_list_json_has_the_keys_the_client_reads():
    out = json.loads(ED.list_json(D, NOW))
    assert list(out) == ["1004", "101", "1001"]
    stamp = int(NOW.timestamp())
    assert out["1001"] == {"1": stamp - 2, "2": 9 * 3600, "3": [-1, -1, -1], "9": [-1, -1, -1], "10": 0}
    assert out["1004"]["1"] > out["101"]["1"] > out["1001"]["1"]                                          # 客户端按开始时间从大到小排：照这里的顺序
    assert out["1004"]["9"] == [1] and out["1004"]["3"] == [-1]


def test_original_dates_come_from_the_dated_cron_rows():
    assert ED.original_dates(D) == {1001: ("2019-10-24", "2019-11-01"), 1003: ("2019-11-07", "2019-11-07")}


def call(cmd, rid=9):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(NOW), {}, design=D)
    return router.dispatch(ctx, Rpc.make(S_EVENT_DUNGEON, u32=[[cmd], []], u64=[[rid]], strs=[[]]))


def test_public_list_route_replies_18_complete_with_the_json():
    [out] = call(17)
    assert out.index == C_EVENT_DUNGEON and out.u32 == ((18,), (0, 1)) and out.u64 == ((9,),)
    assert list(json.loads(out.strs[0][0])) == ["1004", "101", "1001"]


def test_private_list_is_empty_and_multiplayer_requests_are_refused():
    [out] = call(19)
    assert out.u32 == ((20,), (0,))
    for up, down in ((23, 24), (25, 32), (33, 34)):
        [out] = call(up)
        assert out.u32 == ((down,), (N.M.errno["WrongEventType"],))


def test_taken_over_routes():
    router = Router()
    N.register(router)
    assert sorted(c for i, c in router.routes() if i == S_EVENT_DUNGEON) == [17, 19, 23, 25, 33]   # 21 / 35 / 37 / 41 手游客户端不发，留给旧实现


def test_instance_list_json_has_one_entry_per_difficulty_with_clear_and_new_flags():
    rows = json.loads(ED.instance_list_json(1001, [1002]))
    assert [(r["1"], r["8"], r["9"], r["10"], r["11"], r["42"]) for r in rows] == [
        (1001, True, False, True, "", 0), (1002, True, True, False, "S", 0), (1003, True, False, True, "", 0)]   # 通关过没记评价的算 S
    assert json.loads(ED.instance_list_json(1001, [1002], {"1002": "B"}))[1]["11"] == "B"
    assert json.loads(ED.instance_list_json(1007, None)) == []                                       # 没配的副本：空列表


def test_get_list_route_replies_262_with_the_instance_and_the_json():
    from server.ids import C_DUNGEON, S_DUNGEON
    from server.modules import dungeon as DN
    router = Router()
    DN.register(router)
    ctx = Ctx(FixedClock(NOW), {"dgn_cleared": [1004]}, design=D)
    [out] = router.dispatch(ctx, Rpc.make(S_DUNGEON, s32=[[6], [1002]], strs=[[]]))
    assert out.index == C_DUNGEON and out.s32 == ((262,), (1002,))
    assert json.loads(out.strs[0][0]) == [{"1": 1004, "8": True, "9": True, "10": False, "11": "S", "42": 0}]
