"""地城通关结算（services/dungeon_result、modules/dungeon 的通关）：评价、记录、次数上限、259。不依赖游戏数据，表和楼层借 test_dungeon 的假数据。"""
import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.ids import C_DUNGEON, C_ENERGY, C_LEVEL                                   # noqa: E402
from server.services import currency as CUR                        # noqa: E402
from server.services import dungeon as DG                          # noqa: E402
from server.services import dungeon_result as DR                   # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services import event_dungeon as ED                    # noqa: E402
from server.tests import test_dungeon as T                         # noqa: E402
from server.tests.test_dungeon import D, FLOORS, NOW, NOW_TS, Fights, call, state, setup  # noqa: E402,F401

RULES = {"rank": [["A", 0.7], ["B", 0.4]], "below": "C", "ko_cap": "A", "first_s": {"currency": {"1": 100}}}
DAY = "2026-11-24"                                                 # NOW 的业务日
RUN = {"instance": 101, "section": 101, "floors": ["20001_00000", "20002_00000"], "floor": 1, "ap": 5, "paid": True}


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.setattr(DR, "rules", lambda path=None: RULES)


def test_tally_counts_mobs_and_chests_on_every_floor_up_to_this_one():
    run = dict(RUN, spawned={"0": [10700114]}, opened=["0:10200125", "0:10700114", "0:10600151"])
    got = DR.tally(FLOORS, run, {"20001_00000": ["10100226"], "20002_00000": []})
    assert got == {"mobs": [2, 1], "chests": [3, 2]}                    # 破坏箱（10600151）不算；锚点刷的宝箱算
    assert DR.tally(FLOORS, dict(RUN, floor=0), None) == {"mobs": [1, 0], "chests": [2, 0]}


def test_rank_needs_everything_for_s_and_ko_caps_it():
    full = {"mobs": [2, 2], "chests": [2, 2]}
    assert DR.rank(RULES, full, False) == "S" and DR.rank(RULES, full, True) == "A"
    assert DR.rank(RULES, {"mobs": [5, 4], "chests": [5, 3]}, False) == "A"      # 70%
    assert DR.rank(RULES, {"mobs": [5, 2], "chests": [5, 2]}, False) == "B"      # 40%
    assert DR.rank(RULES, {"mobs": [5, 1], "chests": [5, 2]}, False) == "C"
    assert DR.rank(RULES, {"mobs": [0, 0], "chests": [0, 0]}, False) == "S"      # 楼层上什么都没有


def test_record_keeps_the_best_rank_counts_today_and_knows_the_first_s():
    s = {}
    assert DR.record(s, 101, "B", DAY) is False
    assert DR.record(s, 101, "S", DAY) is True
    assert DR.record(s, 101, "A", DAY) is False and DR.record(s, 101, "S", DAY) is False   # 第一次 S 才算
    assert s[DR.CLEARED] == [101] and s[DR.RANKS] == {"101": "S"} and s[DR.PASSES] == {"day": DAY, "count": {"101": 4}}
    assert DR.today_counts(s[DR.PASSES], "2026-11-25") == {}                     # 换日从 0 开始
    DR.record(s, 101, "C", "2026-11-25")
    assert s[DR.PASSES] == {"day": "2026-11-25", "count": {"101": 1}}


def test_old_saves_cleared_without_a_rank_count_as_s():
    s = {DR.CLEARED: [101]}                                                      # 评价系统之前通关的（旧实现的 rank_of 当 S）
    assert DR.best_rank(s[DR.CLEARED], {}, 101) == "S" and DR.best_rank([], {}, 101) == ""
    assert DR.record(s, 101, "S", DAY) is False and s[DR.RANKS] == {"101": "S"}   # 不再发首次 S
    [entry] = json.loads(ED.instance_list_json(101, [101], {}))
    assert entry["11"] == "S"


def test_first_s_bc_shows_what_was_actually_given(monkeypatch):
    monkeypatch.setattr(DR, "rank", lambda configured, counts, ko: "S")
    s, fights = state(), Fights()
    s["currencies"] = {"1": [CUR.BC_CAP - 30, 0]}                               # 离上限只差 30
    out = clear_run(s, fights)
    assert CUR.get(s, CUR.BC) == CUR.BC_CAP and out[-2].s32[1][7] == 30
    assert json.loads(out[-2].strs[0][1])["91"] == {"1": 30}


def test_remaining_per_difficulty_and_entering_refused_when_used_up(monkeypatch):
    row = {"_id": 1001, "_instanceId": 1001, "_passLimit": "-1,1,2", "_bannerSortOrder": 1, "_banner2": 0}
    monkeypatch.setitem(ED.SECTIONS, 1001, [1001, 1002, 1003])
    assert ED.remaining(row, {}) == [-1, 1, 2]
    assert ED.remaining(row, {"1001": 5, "1002": 1, "1003": 1}) == [-1, 0, 1]
    monkeypatch.setitem(T.TABLES["event_dungeon"], 101, dict(T.TABLES["event_dungeon"][101], _passLimit="1"))
    s = state()
    with pytest.raises(DG.Refused):
        DG.start(D, FLOORS, s, EN.Rules(D), 101, 101, NOW.date(), NOW_TS, __import__("random").Random(1), {"101": 1})
    assert DG.start(D, FLOORS, s, EN.Rules(D), 101, 101, NOW.date(), NOW_TS, __import__("random").Random(1), {})["section"] == 101


def test_lists_show_remaining_counts_and_the_best_rank():
    listed = json.loads(ED.list_json(D, NOW, {"101": 3}))
    assert listed["101"]["9"] == [-1]
    [entry] = json.loads(ED.instance_list_json(101, [101], {"101": "A"}))
    assert entry["9"] is True and entry["11"] == "A"


def test_result_data_has_the_counts_and_the_dictionaries():
    data = json.loads(DR.result_data({"mobs": [2, 1], "chests": [3, 3]}, True, {"currency": {"32": 4, "33": 0}, "items": {"30002": 2}}))
    assert data["50"] == [2, 1] and data["51"] == [3, 3] and data["55"] == [1, 0] and data["60"] == []
    assert not {"52", "53", "54", "56"} & set(data)                                   # 没有记录的行不给键（空列表客户端越界）
    assert data["91"] == {"32": 4} and data["92"] == {"30002": 2} and data["93"] == {}


def clear_run(s, fights, events=None):
    call(s, 0, (101, 101), fights)
    call(s, 22, (), fights)
    call(s, 2, (10400155, 4, 51, 41), fights)                        # 去最后一层
    return call(s, 2, (10400195, 4, 0, 0), fights, events)                    # 最后一层的出口


def test_clearing_records_the_pass_grants_exp_and_sends_success(monkeypatch):
    monkeypatch.setitem(T.TABLES["dgn_section_info"], 101, dict(T.TABLES["dgn_section_info"][101], _expValue=200))
    s, fights = state(), Fights()
    emitted = []
    out = clear_run(s, fights, SimpleNamespace(emit=lambda name, ctx, **data: emitted.append((name, data.get("what")))))
    assert ("combat", {"dungeon": 1}) in emitted and out[0].s32 == ((258,), (10400195, 4, 0, 1)) and [o.index for o in out[-2:]] == [C_ENERGY, C_LEVEL]
    assert out[-3].s32 == ((262,), (101,))
    assert json.loads(out[-3].strs[0][0])[0]["9"] is True                              # 通关后主动推新的选关列表
    ints, strs = out[-4].s32[1], out[-4].strs[0]
    assert out[-4].s32[0] == (259,) and ints[:3] == (101, 101, DR.SUCCESS) and ints[6] == 200 and strs[0] in "ABC"
    assert json.loads(strs[1])["50"] == [2, 0] and (s["player_lv"], s["player_xp"]) == (2, 0)
    assert s[DR.CLEARED] == [101] and s[DR.PASSES]["count"] == {"101": 1} and s["dungeon_run"]["cleared"] is True
    assert call(s, 2, (10400195, 4, 0, 0), fights)[0].s32[0] == (2457,)  # 结算过了，再碰出口不再结算
    assert s[DR.PASSES]["count"] == {"101": 1}


def test_first_s_gives_the_bc_once(monkeypatch):
    monkeypatch.setattr(DR, "rank", lambda configured, counts, ko: "S")
    s, fights = state(), Fights()
    out = clear_run(s, fights)
    ints = out[-2].s32[1]
    assert CUR.get(s, CUR.BC) == 100 and ints[3] == 1 and ints[7] == 100
    assert json.loads(out[-2].strs[0][1])["91"] == {"1": 100}
    assert json.loads(out[-1].strs[0][0])[0]["11"] == "S"
    call(s, 5, (), fights)
    out = clear_run(s, fights)
    assert CUR.get(s, CUR.BC) == 100 and out[-2].s32[1][7] == 0               # 第二次 S 不再给


def test_flop_gift_from_the_result_row_is_given_and_shown(monkeypatch):
    monkeypatch.setitem(T.TABLES, "dgn_result", {101: {"_id": 101, "_giftString": "5004", "_giftCardName": "BonusCard_Water"}})
    s, fights = state(), Fights()
    out = clear_run(s, fights)
    ints, strs = out[-2].s32[1], out[-2].strs[0]
    assert ints[4] == 1 and json.loads(strs[2]) == {"currency": {"32": 4}, "item": {}, "role": {}}
    assert CUR.get(s, 32) == 4 and json.loads(strs[1])["91"]["32"] == 4


def test_clear_items_are_given_and_listed(monkeypatch):
    monkeypatch.setattr(DR, "rules", lambda path=None: {**RULES, "clear": {"101": {"30002": [4, 4]}}})
    s = state()
    out = clear_run(s, Fights())
    shown = next(o.strs[0][1] for o in out if o.s32 and o.s32[0] == (259,))
    assert json.loads(shown)["92"] == {"30002": 4} and [r["a"] for r in s["items"].values()] == [4]
