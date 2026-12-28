"""design/pc_event_dungeon.py：PC 版后期的活动副本；服务器的配置和它对得上。"""
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import dungeon_floors as DF  # noqa: E402
from design import pc_dungeon as P  # noqa: E402
from design import pc_event_dungeon as L  # noqa: E402
from design import pc_floors as F  # noqa: E402
from server.services import dungeon_battle as DB  # noqa: E402
from server.services import dungeon_loot as DL  # noqa: E402
from server.services import event_dungeon as ED  # noqa: E402

# 一个四档的活动：头目 1、地图上的 2 和 3、随从 4；第四档用写死数值的 9–12
EVENT = {"event": 50, "instance": 149, "first": 2989, "tiers": 4, "roles": 1, "top": 9, "zh": "中文名"}
SKINS = {1: "boss", 2: "a", 3: "b", 4: "pet"}
ROLES = {r + shift: {"_id": r + shift, "_modelInfo": r, "_hp": 3000 if not shift else 400000, "_hpr": 0 if shift else 20} for r in SKINS for shift in (0, 8)}
ROLES |= {5: {"_id": 5, "_modelInfo": 4, "_hp": 9999, "_hpr": 999}}
GROUPS = {101: ("a", 0), 102: ("b", 0), 103: ("boss", 2), 104: ("a", 0), 105: ("boss", 2)}


def box(number, *slots):
    kinds, items, amounts = zip(*slots, *[(0, 0, 0)] * (7 - len(slots)))
    return {"_id": number, "_typeData": list(kinds), "_pidData": list(items), "_amountData": list(amounts)}


PC = {"role": ROLES, "role_model_info": {i: {"_battleModel": "%s/%s" % (s, s)} for i, s in SKINS.items()},
      "mob_group": {g: {"_id": g, "_skin": s, "_mobClass": c} for g, (s, c) in GROUPS.items()},
      "dgn_section_info": {s: {"_id": s, "_suggestPower": p, "_secNameId": s, "_resultId": 1} for s, p in zip(range(2989, 2993), ("16000+", "28000+", "44000+", "70000+"))},
      "giftbox": {1: box(1, (3, 7903, 1), (1, 16, 60), (2, 1138, 1), (2, 3011, 10), (4, 9, 1), (2, 161, 20), (2, 1077, 60)), 2: box(2, (2, 1138, 1)), 3: box(3, (2, 1138, 1)), 4: box(4, (2, 1138, 1)), **{r: box(r, (2, 1138, 1)) for r in range(9, 13)}},
      "item": {i: {"_itemName": i} for i in (1138, 3011, 161, 1077)}, "event_dungeon": {50: {"_id": 50, "_instanceId": 149, "_passLimit": "1,1,1"}},
      "dgn_instance_info": {149: {"_id": 149, "_instNameId": 9}}, "text": {i: {"_text": t} for i, t in ((9, "閃光の矢"), (1138, "青"), (1077, "剣"), (3011, "札"), (161, "徽章"), *((s, "閃光の矢-" + t) for s, t in zip(range(2989, 2993), ("中級", "上級", "究極", "煉獄"))))},
      "dgn_result": {1: {"_id": 1}}, "dgn_break_box": {6204: {"_id": 6204, "_skin": "obj056_01"}, 1: {"_id": 1, "_skin": "x"}}, "salvage_group": {}, "trigger": {}}
MOBILE = {"giftbox": {}, "item": {1138: {"_itemName": 1138, "_class": 9}, 1077: {"_itemName": 1077, "_class": 9}, 3011: {"_itemName": 1, "_class": 9}, 161: {"_itemName": 161, "_class": 0}},
          "text": {1: {"_text": "別物"}, 1138: {"_text": "青"}, 1077: {"_text": "剣"}, 161: {"_text": "徽章"}}, "text_zh": {1138: {"_text": "藍"}}}
FLOORS = {2989: {101, 102, 103}, 2992: {104, 105}}


@pytest.fixture
def one_event(monkeypatch):
    own = {s: L.PAIRS[s] for s in range(2989, 2993)}
    for module, name, value in ((L, "EVENTS", [EVENT]), (L, "DUNGEONS", {50: own}), (L, "QUARTZ_ROLES", ()), (P, "DUNGEONS", {50: own}), (P, "PLACES", own), (P, "KEYED", {})):
        monkeypatch.setattr(module, name, value)


def test_floors_and_difficulties_line_up():
    assert len(L.PAIRS) == 302 and [L.PAIRS[s] for s in (2906, 2909, 2910, 2933, 2934, 3000, 2101, 2307)] == [
        (59009, 59010), (59015,), (59016, 59017), (59062, 59063), (59070, 59071), (59202, 59203), (59204, 59205), (59616, 59617)]
    assert all(len(pair) == 2 for own in L.DUNGEONS.values() for pair in own.values())
    numbers = [n for pair in P.SECTIONS.values() for n in pair]
    assert len(numbers) == len(set(numbers)) and all(DF.SECTIONS[s] == pair for s, pair in P.SECTIONS.items())


def test_banners_name_the_event_or_nothing(one_event, monkeypatch):
    for own, want in (({50: 5068}, 5068), ({}, L.BANNER)):
        monkeypatch.setattr(L, "BANNERS", own)
        assert P.new_rows(PC, FLOORS, MOBILE, boxes={6204})["event_dungeon"][0]["_banner2"] == want


def test_the_reward_list_fits_the_panel():
    assert L.listed("題", ["甲★2の状", "甲★3の状", "乙★1", "丙"]) == "題\n甲★2/3の状\n乙★1\n丙"
    assert L.listed("題", ["甲", "乙", "丙", "丁"]).count("\n") == 4 and L.listed("題", ["甲", "乙", "丙", "丁", "戊"]) == "甲\n乙\n丙\n丁\n戊"


def test_the_server_offers_the_same_difficulties():
    assert all(ED.SECTIONS[e["instance"]] == list(L.DUNGEONS[e["event"]]) for e in L.EVENTS) and ED.SECTIONS[249] == list(L.DUNGEONS[L.QUARTZ])
    listed = [s for sections in ED.SECTIONS.values() for s in sections]
    assert len(listed) == len(set(listed)) and all(e["instance"] in ED.PORTED for e in L.EVENTS)


def test_enemies_are_told_by_their_model_and_bring_the_ones_not_shown(one_event):
    got = L.battles(PC, FLOORS)
    base = L.ROLE_BASE
    assert [[r - base for r, _ in one["enemies"]] for one in got[2989].values()] == [[2, 4], [3, 4], [1, 4]]
    assert [[r - base for r, _ in one["enemies"]] for one in got[2992].values()] == [[10, 12], [9, 12]]
    assert got[2989][101]["lv"] == 60 and got[2992][104]["lv"] == 125 and [L.level(p) for p in ("3900+", "15000+", "35000+")] == [30, 115, 82]


def test_a_model_nobody_has_stops_the_build(one_event):
    with pytest.raises(SystemExit, match="101"):
        L.battles({**PC, "mob_group": {**PC["mob_group"], 101: {"_id": 101, "_skin": "who", "_mobClass": 0}}}, FLOORS)


def test_gifts_keep_what_the_mobile_game_can_use(one_event):
    got = L.gift(PC, MOBILE, 1)
    assert got["_id"] == L.ROLE_BASE + 1 and [x for x in zip(*(got[c] for c in L.COLUMNS)) if x[0]] == [(1, 16, 60), (2, 1138, 1)]
    template = {L.GIFTS_LIKE + 1: box(1, (2, 1138, 5)), L.GIFTS_LIKE + 2: box(1, (2, 1138, 7))}
    assert L.gift({**PC, "giftbox": {2: box(2, (2, 161, 1)), **template}}, MOBILE, 2)["_amountData"][0] == 5
    late = {**PC, "giftbox": {L.GIFTS_LIKE + 2: box(1, (2, 1138, 7)), L.GIFTS_LIKE + 10: box(1, (2, 1138, 8))}}
    assert [L.gift(late, MOBILE, r)["_amountData"][0] for r in (3, 11)] == [7, 8]


def test_rows_of_an_event(one_event):
    rows = P.new_rows(PC, FLOORS, MOBILE, boxes={6204})
    event, texts, zh = rows["event_dungeon"][0], {r["_id"]: r["_text"] for r in rows["text_jp"]}, {r["_id"]: r["_text"] for r in rows["text_zh"]}
    assert event["_id"] == 2050 and event["_passLimit"] == "1,1,1,1" and zh[event["_name"]] == "中文名" and "藍" in zh[event["_desc2"]] and texts.keys() == zh.keys()
    assert [(zh[r["_secNameId"]], texts[r["_secNameId"]], r["_difficulty"]) for r in rows["dgn_section_info"]][2:] == [("中文名-究極", "閃光の矢-究極", 3), ("中文名-煉獄", "閃光の矢-煉獄", 3)]
    assert {r["_secDescribeId"] for r in rows["dgn_section_info"]} == {event["_desc2"]} and event["_banner2"] == L.BANNER
    assert rows["dgn_instance_info"] == [{"_id": 149, "_instNameId": event["_name"], "_describeId": event["_name"]}]
    assert rows["dgn_break_box"] == [{"_id": 6204, "_skin": "obj041_01"}]
    used = {r for one in rows[P.LINEUP] for r, _ in one["enemies"]}
    assert used == {r["_id"] for r in rows["role"]} == {r["_id"] for r in rows["giftbox"]} and all(map(L.ported, used))

    class Design:
        def row(self, table, i):
            return next((r for r in rows[table] if r["_id"] == i), None)
    assert P.battle(P.group(2989, 101), Design()) == {"enemies": rows[P.LINEUP][0]["enemies"], "lv": 60, "gift": True} and P.battle(P.group(2989, 999), Design()) is None


def test_text_numbers_the_mobile_game_uses_are_found():
    assert L.taken([{"_id": 5}, {"_id": 6}, {"_id": 7}], {5: {}}, {7: {}, 8: {}}) == [5, 7]


def test_placeholders_leave_the_new_enemies_alone():
    roles = {i: {"_id": i, "_modelInfo": 1, "_rarity": 0, "_hp": hp} for i, hp in ((5, 100), (L.ROLE_BASE + 5, 50))}
    assert DF.pick_role("a", roles, {1: {"_battleModel": "a/a"}})["_id"] == 5


def test_the_quartz_treasury_is_configured():
    rules, chests = DB.rules(), DL.rules()["salvage"]
    fights = [rules[str(P.group(3801 + i, 3801 + i * 2 + boss))] for i in range(7) for boss in (0, 1)]
    assert {r - L.ROLE_BASE for one in fights for r, _ in one["enemies"]} == set(L.QUARTZ_ROLES) and {one["lv"] for one in fights} == {99}
    rng = random.Random(0)
    for i in range(7):
        common = [DL.chest(DL.rules(), None, "f", 1, 22009 + i * 2, {}, 1, rng) for _ in range(60)]
        assert {t for got in common for t in got["currency"]} == {16, 32 + i} and any(got["items"] for got in common)
        (item,), = [DL.chest(DL.rules(), None, "f", 1, 22010 + i * 2, {}, 1, rng)["items"]]
        assert item in chests[str(22010 + i * 2)]["one"] and 300000 + i * 2000 < item < 302000 + i * 2000


def test_what_the_mobile_game_lacks_is_swapped():
    assert F.familiar('{"ArtTableName": "snow_003_art", "ModelName": "saku_01_gate", "x": "obj056_01"}') == '{"ArtTableName": "road_003_art", "ModelName": "road_01_gate", "x": "obj041_01"}'


def test_props_nobody_can_reach_are_left_out():
    enemy = {"Kind": 1, "Uid": 1, "MobId": 7, "IgnoreInResult": True}
    gate = {"Kind": 5, "Uid": 2, "NonInteractive": True, "DefaultOn": False, "TriggerId": 0, "LaunchId": 0}
    cells = [{"IsMovable": walk, "TileId": {"x": x, "y": 0}, "Interact": it} for x, walk, it in ((0, False, enemy), (1, False, gate), (2, True, enemy), (3, True, {"Kind": 7, "Uid": 3}))]
    out = {x: (walk, it and it["Uid"]) for x, _, walk, it in F.on_mobile(cells, {(2, 0), (4, 0)}, (4, 0))}
    assert out == {0: (False, None), 1: (False, None), 2: (True, 1), 3: (False, None), 4: (True, 3)}
