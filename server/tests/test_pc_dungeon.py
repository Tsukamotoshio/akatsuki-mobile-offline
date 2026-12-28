"""design/pc_dungeon.py：PC 版独有的探索地 → 手游的行和楼层；服务器的配置和它对得上。"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import dungeon_floors as DF  # noqa: E402
from design import pc_dungeon as P  # noqa: E402
from server.services import dungeon_battle as DB  # noqa: E402
from server.services import dungeon_loot as DL  # noqa: E402
from server.services import dungeon_result as DR  # noqa: E402
from server.services import event_dungeon as ED  # noqa: E402

SEPITH = {1 + i: tuple(70001 + i * 20 + n for n in (12, 0, 3, 6)) for i in range(7)} | {26 + i: tuple(70401 + i * 20 + n for n in (12, 0, 3, 6)) for i in range(7)}
MOBS = {**SEPITH, 8: (3225, 3201, 3208, 3215), 9: (3622, 3601, 3608, 3615), 18: (3651, 3656, 3661), 19: (3701, 3706, 3711), 20: (3751, 3756, 3761)}          # 各难度第一个敌人组
INSTANCES = {**{i: 100 + i for i in range(1, 10)}, 18: 117, 19: 118, 20: 119, **{i: 98 + i for i in range(26, 33)}}


def floor(mob):
    enemy = {"Kind": 1, "Uid": 101000001, "MobId": mob, "ModelName": "empty", "Direction": 0}
    cell = {"IsMovable": True, "TileId": {"x": 0, "y": 0}, "Interact": enemy}
    return json.dumps({"Buildings": {"0": {"SpaceId": 0, "DataName": "stre_701_design", "Degree": 0, "RoomData": {"ArtTableName": "stre_701_art", "GridDatas": {"0": cell}}}}})


SOURCE = {"%d_%05d" % (number, n): floor(mob + n) for pc, mobs in MOBS.items() for (normal, boss), mob in zip(P.DUNGEONS[pc].values(), mobs) for number, n in ((normal, 1), (boss, 0))}
SOURCE["36001_00002"], SOURCE["36001_00003"] = floor(3603), floor(3601).replace('"Kind": 1', '"Kind": 10')                  # 触发器：不收的变体
MOBILE = {t: {} for t in ("giftbox", "item", "text", "text_zh")}
PC = {"role": {}, "event_dungeon": {i: {"_id": i, "_instanceId": n} for i, n in INSTANCES.items()}, "dgn_instance_info": {i: {"_id": i} for i in range(100, 140)}, "dgn_break_box": {7001: {"_id": 7001, "_skin": "x"}, 5298: {"_id": 5298, "_skin": "x"}},
      "dgn_section_info": {s: {"_id": s, "_secType": 1, "_resultId": s, "_ap_ticket": 40, "_suggestPower": "3900"} for s in P.PLACES}, "dgn_result": {s: {"_id": s, "_giftString": "17002" if s == 2001 else ""} for s in P.PLACES},
      "giftbox": {i: {"_id": i} for i in (16001, 17002, *range(900001, 900600))},
      "mob_group": {g: {"_id": g, "_skin": "oc000_%d" % g, "_mobClass": 0} for g in (*range(3200, 3800), *range(70001, 70600))},
      "salvage_group": {i: {"_id": i, "_skin": "obj005_01", "_prepareTrigger": 56301} for i in range(22001, 22009)}, "trigger": {56301: {"_id": 56301}}}


@pytest.fixture(autouse=True)
def without_the_late_events(monkeypatch):
    """后期活动在 test_pc_event_dungeon.py 里测。"""
    old = {pc: P.DUNGEONS[pc] for pc in MOBS}
    monkeypatch.setattr(P, "DUNGEONS", dict(sorted(old.items(), key=lambda kv: list(P.DUNGEONS).index(kv[0]))))
    monkeypatch.setattr(P, "PLACES", {s: pair for sections in P.DUNGEONS.values() for s, pair in sections.items()})
    monkeypatch.setattr(P, "SECTIONS", {s: P.SECTIONS[s] for s in P.PLACES})
    for name, empty in (("DUNGEONS", {}), ("EVENTS", []), ("QUARTZ_ROLES", ())):
        monkeypatch.setattr(P.late, name, empty)


def build():
    return P.build(SOURCE, {"stre_701": {"TileDatas": {}}}, PC, MOBILE)


def test_every_difficulty_gets_its_own_floors_and_enemies():
    texts, rows = build()
    assert {n for n in texts if n[:4] == "3601"} == {"36011_00001", "36011_00002", "36012_00000"} and {int(n[:5]) for n in texts} == {n for pair in P.SECTIONS.values() for n in pair}
    easy, normal = (DF.parse(texts[n]) for n in ("36041_00001", "36011_00001"))
    assert [(i["sid"], *f["chars"]) for f in (easy, normal) for i in DF.interacts(f)] == [(360403623, "oc000_3623"), (360103602, "oc000_3602")]
    assert {i["sid"] for t in texts.values() for i in DF.interacts(DF.parse(t))} == {r["_id"] for r in rows["mob_group"]}


def test_rows_keep_the_pc_values_but_for_the_columns_that_differ():
    rows = build()[1]
    assert [(r["_id"], r["_instanceId"]) for r in rows["event_dungeon"]] == [(2000 + i, 901 if i == 1 else INSTANCES[i]) for i in P.DUNGEONS]
    assert [r["_id"] for r in rows["dgn_instance_info"]] == [901 if i == 1 else INSTANCES[i] for i in P.DUNGEONS]
    assert [r["_id"] for r in rows["dgn_break_box"]] == [7001] and {16001, 17002, 900001, 900014} <= {r["_id"] for r in rows["giftbox"]}
    assert {(r["_ap_ticket"], r["_secType"], r["_campingScenes"]) for r in rows["dgn_section_info"]} == {(40, 0, "21")}
    assert [r["_id"] for r in rows["dgn_result"]] == sorted(P.PLACES)
    assert [r["_id"] for r in rows["salvage_group"]] == [22001, 22002, 22003, 22004] and [r["_id"] for r in rows["trigger_JAPAN"]] == [56301]


def test_a_floor_without_any_usable_variant_stops_the_build():
    with pytest.raises(SystemExit, match="36041"):
        P.build({**SOURCE, "36007_00001": SOURCE["36001_00003"]}, {"stre_701": {"TileDatas": {}}}, PC, MOBILE)


def test_numbers_do_not_meet_the_mobile_ones():
    own = {n for section, pair in DF.SECTIONS.items() if section not in P.SECTIONS and section not in P.late.OWNER for n in pair}
    assert not own & {n for pair in P.SECTIONS.values() for n in pair} and all(DF.SECTIONS[s] == pair for s, pair in P.SECTIONS.items())


def test_the_server_offers_the_same_difficulties_and_knows_every_enemy_group():
    assert {i: ED.SECTIONS[i] for i in ED.SECTIONS if i in ED.PORTED and ED.SECTIONS[i][0] in P.PLACES} == {P.INSTANCES.get(INSTANCES[pc], INSTANCES[pc]): list(sections) for pc, sections in P.DUNGEONS.items()}
    used = {3601: range(3601, 3608), 3602: range(3608, 3615), 3603: range(3615, 3622), 3604: (3622, 3623),                     # PC 楼层上的
            3201: (*range(3201, 3208), 3222), 3202: (3208, 3209, *range(3211, 3215), 3223), 3203: (*range(3215, 3222), 3224), 3204: (3225, 3226, 3227),
            **{base + t: range(base + t * 5, base + t * 5 + 4) for base in (3651, 3701, 3751) for t in range(3)}}
    assert {P.group(s, g) for s, groups in used.items() for g in groups} == {int(g) for g in DB.rules() if int(g) // 100000 in P.PLACES}


def test_only_the_treasury_has_chests_and_they_need_the_keys_it_gives():
    rules = DL.rules()
    for section in P.PLACES:
        keyed = P.KEYED.get(section)
        assert rules["anchors"].get(str(section)) == ({"salvage": keyed, "count": 15} if keyed else None) and section >= rules["anchors_empty_from"] and DL.start_items(rules, section) == ({112: 3} if keyed else {})
        assert not keyed or len(rules["salvage"][str(keyed)]["currency"]["16"]) == 4
    assert {int(s) for s in DR.rules()["clear"]} == {s for s in P.PLACES if s > 3201 and s != 3204}                          # 初級、中級的宝物庫 wiki 没有通关物品


def test_a_battle_can_drop_a_set_number_of_things():
    booked = {"group": 1, "roles": [5, 5]}
    assert DB.drops(booked, {"1": {"drops": [112], "count": [3, 3]}}, random.Random(0)) == {112: 3}
    assert DB.drops(booked, {"1": {"drops": [112]}}, random.Random(0)) == {112: 2} and DB.drops(booked, {"1": {"count": [3, 3]}}, random.Random(0)) == {}


def test_a_chest_draws_one_amount_and_a_clear_one_of_the_sets():
    got = {DL.chest(DL.rules(), None, "f", 1, 22003, {}, 3, random.Random(n))["currency"][16] for n in range(40)}
    assert got == {32000, 48000, 64000, 80000}
    assert {tuple(DR.clear_items(DR.rules(), 3653, random.Random(n))) for n in range(20)} == {(286,), (289,)}


class Rows:
    def row(self, table, i):
        return PC[table].get(i % 100000 if table == "mob_group" else i)


def test_a_sepith_dungeon_uses_the_original_enemies_boxes_and_drops():
    entry = P.battle(P.group(2001, 70001), Rows())
    assert entry == {"enemies": [[900001, 3]], "lv": 30, "gift": True} and P.battle(P.group(3601, 3601), Rows()) is None
    booked = {"group": 200170001, "roles": [900001] * 3}
    assert DB.gifts(booked, {"200170001": entry}) == [900001] * 3 and DB.gifts(booked, {"200170001": 900001}) == [] and DB.lineup(200170001, {}, {"200170001": entry}) == ([900001] * 3, 30)
    assert [P.box_gift(b) for b in (7001, 7003, 7005, 7007, 7011, 7067, 7071, 7137, 1001, 7141)] == [16001, 16002, 16003, 16022, 16004, 16028, 16029, 16056, None, None]
    texts, _ = build()
    packs = P.bundles(texts)
    assert packs[P.FLOOR_KEY % 1].keys() == {n for n in texts if int(n[:5]) in {k for s in P.DUNGEONS[1] for k in P.SECTIONS[s]}} and sum(map(len, packs.values())) == len(texts)
