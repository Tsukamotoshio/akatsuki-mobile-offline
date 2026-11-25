"""地城进出（services/dungeon、modules/dungeon）：开一局、楼层信息、AP 在楼层建好时才扣、撤退、离开。不依赖游戏数据，表和楼层是假的。"""
import json
import os
import random
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_DUNGEON, C_ENERGY, S_DUNGEON              # noqa: E402
from server.modules import dungeon as N                            # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import dungeon as DG                          # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services import schedule                               # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 24, 21, 0, tzinfo=JST)                   # 周二，业务日 11-24
NOW_TS = NOW.timestamp()

TABLES = {
    "event_dungeon": {r["_id"]: r for r in ({"_id": 101, "_instanceId": 101, "_passLimit": "-1", "_bannerSortOrder": 1, "_banner2": 0},
                                             {"_id": 1001, "_instanceId": 1001, "_passLimit": "-1,-1,-1", "_bannerSortOrder": 1, "_banner2": 0})},
    "dgn_section_info": {101: {"_id": 101, "_ap_ticket": 5, "_resultId": 101, "_defalutCP": 50},
                         1001: {"_id": 1001, "_ap_ticket": 20, "_resultId": 1001, "_defalutCP": 25},
                         1002: {"_id": 1002, "_ap_ticket": 20, "_resultId": 1002, "_defalutCP": 25}},
    "cron": {0: {"_action": 3, "_intargs": [101, 24, 0, 0], "_wday": "1,2,3,4,5,6,7", "_year": "", "_month": "", "_day": ""}},
    "energy": {t: {"_energyDefault": d, "_energyCapDefault": c, "_energyAutoFillType": 0, "_energyAutoFillParam": p}
               for t, (d, c, p) in {1: (40, 40, "360"), 16: (8, 8, "3600"), 17: (3, 3, "3600"), 256: (3, 3, "21600"), 4096: (10, 10, "900")}.items()},
}
FLOORS = {"sections": {"101": {"pool": ["20001_00000"], "boss": "20002_00000"},
                       "1001": {"pool": ["30001_00001", "30001_00002"], "boss": "30002_00000"}},
          "floors": {"20001_00000": {"born": 10500101, "interacts": []}, "20002_00000": {"born": 0, "interacts": []},
                     "30001_00001": {"born": 10500160, "interacts": []}, "30001_00002": {"born": 10500170, "interacts": []},
                     "30002_00000": {"born": 10500180, "interacts": []}}}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


D = Design()


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    picked = {"event_dungeon": []}
    monkeypatch.setattr(schedule, "config", lambda: {**schedule.DEFAULTS, **picked})
    monkeypatch.setattr(DG, "floors", lambda path=None: FLOORS)
    return picked


def state(ap=40):
    return {"energies": {"1": ap}, "energy_cycle": {}}


def test_start_picks_a_normal_variant_then_the_boss_floor_and_only_checks_ap():
    s = state()
    run = DG.start(D, FLOORS, s, EN.Rules(D), 101, 101, NOW.date(), NOW_TS, random.Random(1))
    assert run == {"instance": 101, "section": 101, "floors": ["20001_00000", "20002_00000"], "floor": 0, "ap": 5, "paid": False}
    assert s["energies"] == {"1": 40}                                                           # 进本时不扣


def test_start_refuses_closed_events_unknown_sections_and_too_little_ap(setup):
    for instance, section in ((1001, 1001), (101, 1001), (101, 999)):                         # 1001 没开；101 没有 1001 这个难度；没有这个 section
        with pytest.raises(DG.Refused) as e:
            DG.start(D, FLOORS, state(), EN.Rules(D), instance, section, NOW.date(), NOW_TS, random.Random(1))
        assert e.value.code == DG.ERR_ENTER
    setup["event_dungeon"] = [1001]
    with pytest.raises(DG.Refused) as e:
        DG.start(D, FLOORS, state(ap=19), EN.Rules(D), 1001, 1001, NOW.date(), NOW_TS, random.Random(1))
    assert e.value.code == DG.ERR_AP


def test_floor_json_has_the_keys_the_client_reads():
    run = {"instance": 101, "section": 101, "floors": ["20001_00000", "20002_00000"], "floor": 0, "ap": 5, "paid": False}
    assert json.loads(DG.floor_json(FLOORS, run)) == {"1": "101", "2": "0", "3": "20001_00000", "4": "1", "6": [], "7": [], "12": "0", "38": [],
                                                      "99": "10500101"}
    last = json.loads(DG.floor_json(FLOORS, dict(run, floor=1)))
    assert last["12"] == "1" and last["2"] == "1" and "99" not in last                          # 头目层；没有出生点就不给 99


def test_pay_charges_once_and_refuses_when_the_ap_is_gone():
    s = dict(state(), dungeon_run={"instance": 101, "section": 101, "floors": ["a", "b"], "floor": 0, "ap": 5, "paid": False})
    assert len(DG.pay(s, EN.Rules(D), NOW_TS)) == 1 and s["energies"]["1"] == 35 and s["dungeon_run"]["paid"]
    assert DG.pay(s, EN.Rules(D), NOW_TS) == [] and s["energies"]["1"] == 35
    poor = dict(state(ap=3), dungeon_run=dict(s["dungeon_run"], paid=False))
    with pytest.raises(DG.Refused):
        DG.pay(poor, EN.Rules(D), NOW_TS)
    assert DG.pay(state(), EN.Rules(D), NOW_TS) == []                                          # 没有进行中的一局


def test_team_json_marks_every_member_resumed_with_the_section_cp():
    team = [[{"id": 201, "uid": "role-local-201", "crafts": [1]}], [{"id": 202, "uid": "role-local-202"}]]
    got = json.loads(DG.team_json(D, {"section": 101}, team))
    assert got == [[{"id": 201, "uid": "role-local-201", "crafts": [1], "resume": True, "attribute": {"5": 50.0}}],
                   [{"id": 202, "uid": "role-local-202", "resume": True, "attribute": {"5": 50.0}}]]
    assert "resume" not in team[0][0]                                                          # 不改旧实现给的原型
    assert json.loads(DG.team_json(D, {"section": 101}, [[], []])) == [[], []]


def test_retreat_reply_is_eight_ints_and_four_strings():
    ints, strs = DG.retreat_reply(D, {"section": 101})
    assert ints == [101, 101, DG.RETREAT, 0, 0, 0, 0, 0] and strs[0] == "D" and strs[2:] == ["", ""]
    assert json.loads(strs[1])["91"] == {} and json.loads(strs[1])["60"] == []
    assert DG.retreat_reply(D, None)[0][:3] == [0, 0, DG.RETREAT]


def call(session, cmd, args=()):
    router = Router()
    N.register(router, rng=random.Random(1))
    ctx = Ctx(FixedClock(NOW), session, design=D, legacy={"team_roles": lambda: [[{"id": 201, "uid": "role-local-201"}], []]})
    out = router.dispatch(ctx, Rpc.make(S_DUNGEON, s32=[[cmd], list(args)], strs=[[]]))
    return out


def test_routes_enter_begin_trigger_retreat_exit():
    s = state()
    [enter] = call(s, 0, (101, 101))
    assert enter.index == C_DUNGEON and enter.s32 == ((256,), (101, 0, 0)) and json.loads(enter.strs[0][0])["3"] == "20001_00000"
    assert json.loads(enter.strs[0][1])[0][0]["uid"] == "role-local-201"                         # 第二段是出战队伍
    assert s["dungeon_run"]["paid"] is False and s["energies"]["1"] == 40
    [energy] = call(s, 22)
    assert energy.index == C_ENERGY and s["energies"]["1"] == 35                                  # 楼层建好（22）才扣，不回应答
    assert call(s, 22) == [] and s["energies"]["1"] == 35                                         # 下一层又发 22，不重复扣
    [started] = call(s, 18, (1,))
    assert started.s32 == ((276,), ()) and s["energies"]["1"] == 35                               # 重连的 18 只回 276
    [reward] = call(s, 7)
    assert reward.s32[0] == (259,) and reward.s32[1][:3] == (101, 101, DG.RETREAT)
    [left] = call(s, 5)
    assert left.s32 == ((261,), ()) and not s.get("dungeon_run")


def test_begin_trigger_without_enough_ap_replies_the_error_and_keeps_the_unpaid_run():
    s = state()
    call(s, 0, (101, 101))
    s["energies"]["1"] = 3                                                                      # 进本之后 AP 被改少了
    [err] = call(s, 22)
    assert err.s32 == ((2457,), (DG.ERR_AP,)) and s["energies"]["1"] == 3
    assert s["dungeon_run"]["paid"] is False                                                    # 一局留着，撤退还报得出 section
    [reward] = call(s, 7)
    assert reward.s32[1][:2] == (101, 101)


def test_floors_file_missing_or_broken_is_empty_and_not_cached(tmp_path, monkeypatch):
    monkeypatch.undo()                                                                          # 用真的 floors()
    path = str(tmp_path / "floors.json")
    assert DG.floors(path) == {"sections": {}, "floors": {}}
    (tmp_path / "floors.json").write_text("{", encoding="utf-8")
    assert DG.floors(path) == {"sections": {}, "floors": {}}
    (tmp_path / "floors.json").write_text(json.dumps(FLOORS), encoding="utf-8")
    assert DG.floors(path) == FLOORS                                                            # 生成之后不用重启


def test_refused_enter_replies_the_error_and_starts_nothing():
    s = state(ap=1)
    [err] = call(s, 0, (101, 101))
    assert err.s32 == ((2457,), (DG.ERR_AP,)) and "dungeon_run" not in s
    [err] = call(state(), 0, (1001, 1001))
    assert err.s32 == ((2457,), (DG.ERR_ENTER,))
