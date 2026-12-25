"""能去的城市、人在哪（services/cities，步骤 5c-1）。"""
import json
import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.net.rpc import Rpc                                    # noqa: E402
from server.ids import C_EXPLORATION, S_EXPLORATION                # noqa: E402
from server.modules import exploration                             # noqa: E402
from server.services import cities as CT                           # noqa: E402
from server.tests.counting import Counted  # noqa: E402


def quest(qid, kind=1):
    return {"_id": qid, "_type": kind, "_stepCount": 3, "_triggerOnQualify": 0, "_expirable": False}


def spot(eid, qid, city, enabled, closed):
    return {"_id": eid, "_quest_id": qid, "_city_id": city, "_step_npc_enabled": enabled, "_step_npc_closed": closed}


TABLES = {
    "trigger": {},
    "exploration_city": {i: {"_id": i, "_city_id": c, "_map_id": m, "_city_type": t} for i, (c, m, t) in enumerate(
        ((101, 101, 3), (201, 100, 3), (301, 100, 3), (401, 99, 3), (501, 100, 1), (5001, 100, 4)))},
    "world_event": {i: {"_id": i, "_questID": 0, "_storyPoint": c, "_actionTime": a} for i, c, a in ((20, 301, 2), (21, 5001, 1))},
    "quest": {q["_id"]: q for q in (quest(1), quest(2, 33))},
    "district_event": {r["_id"]: r for r in (
        spot(10, 1, 201, 0, 1), spot(11, 1, 401, 0, 0), spot(12, 1, 5001, 1, 2), spot(13, 1, 501, 2, 0),
        spot(14, 2, 301, 0, 1), spot(15, 0, 301, 0, 1))},
}


class D:
    def table(self, name):
        return TABLES[name]

    def row(self, name, i):
        return TABLES[name].get(int(i))


def state(status=None, done=0, pending=0, **more):
    book = {} if status is None else {"1": {"id": 1, "status": status, "completed_step": done, "pending_step": pending}}
    return {"quests": book, **more}


@pytest.mark.parametrize("s, cities", [
    (state(), {101, 201}),                                         # 能接：接取的城市；常驻柜台（401）、训练关（301）不算
    (state(3, 0, 1), {101, 201, 5001}),                            # 进行中：走到过的步骤
    (state(3, 2, 0), {101, 201, 5001, 501}),
    (state(4, 3, 0), {101, 201, 501}),                             # 做完：城镇留着，街道没去过就不留
    (state(4, 3, 0, visited_cities=[101, 5001], last_city=401), {101, 201, 501, 5001, 401}),
    (state(5), {101}),
])
def test_open_cities(s, cities):
    assert CT.open_cities(D(), s, 0) == cities


def call(s, command, *args):
    router, calls, counted = Router(), [], Counted()
    exploration.register(router)
    legacy = {"exploration_sync": lambda: calls.append("sync"), "event_shop": lambda event: 0}
    ctx = Ctx(FixedClock(datetime(2026, 12, 23, tzinfo=timezone.utc)), s, design=D(), legacy=legacy, events=counted)
    out = router.dispatch(ctx, Rpc.make(S_EXPLORATION, u32=[[command], list(args)], strs=[[]]))
    return [r.u32 for r in out if r.index == C_EXPLORATION], calls + counted


def test_sync_message_names_the_place_and_the_open_maps():
    u32, strs = CT.sync(D(), state(last_city=201, last_map=100), 0, True)
    assert u32 == [[3], [100, 201, 1]]
    assert json.loads(strs[0][0]) == {"city_list": {"101": True, "201": True}, "map_list": {"100": True, "101": True}}
    assert call(state(), 16) == ([], ["sync"])


def test_switching_to_an_open_city_moves_there_and_a_closed_one_is_refused():
    s = state()
    out, calls = call(s, 48, 401)
    assert [tuple(map(tuple, u)) for u in out] == [((65535,), (4095, 401))] and "last_city" not in s
    out, calls = call(s, 48, 201)
    assert [tuple(map(tuple, u)) for u in out] == [((5,), (201, 100))] and calls == [{"liberl": 1}]
    assert (s["last_city"], s["last_map"], s["visited_cities"]) == (201, 100, [101, 201])
    assert call(s, 48, 201)[1] == []                               # 在同一张地图里走动不算大陸移動


def test_the_client_reports_where_it_landed():
    s = state()
    assert call(s, 96, 100, 5001) == ([], [{"liberl": 1}]) and (s["last_city"], s["last_map"]) == (5001, 100)
    before = json.dumps(s)
    assert call(s, 96, 100, 12345) == ([], []) and call(s, 96) == ([], []) and json.dumps(s) == before


def test_a_world_dot_that_opens_a_city_moves_there(monkeypatch):
    monkeypatch.setattr(exploration.ST, "play", lambda ctx, *a: False)
    s = state()
    call(s, 128, 21)
    assert "last_city" not in s                                    # 到了就播剧情的，人还在世界地图上
    call(s, 128, 20)
    assert (s["last_city"], s["last_map"]) == (301, 100)
