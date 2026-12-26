"""design/pc_dungeon.py：PC 版独有的探索地 → 手游的行和楼层；服务器的配置和它对得上。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import dungeon_floors as DF  # noqa: E402
from design import pc_dungeon as P  # noqa: E402
from server.services import dungeon_battle as DB  # noqa: E402
from server.services import dungeon_loot as DL  # noqa: E402
from server.services import dungeon_result as DR  # noqa: E402
from server.services import event_dungeon as ED  # noqa: E402

SECTIONS = (3604, 3601, 3602, 3603)


def floor(mob):
    enemy = {"Kind": 1, "Uid": 101000001, "MobId": mob, "ModelName": "empty", "Direction": 0}
    cell = {"IsMovable": True, "TileId": {"x": 0, "y": 0}, "Interact": enemy}
    return json.dumps({"Buildings": {"0": {"SpaceId": 0, "DataName": "stre_701_design", "Degree": 0, "RoomData": {"ArtTableName": "stre_701_art", "GridDatas": {"0": cell}}}}})


SOURCE = {"36001_00001": floor(3601), "36001_00002": floor(3602), "36002_00000": floor(3607), "36003_00001": floor(3608), "36004_00000": floor(3614),
          "36005_00001": floor(3615), "36005_00002": "",                                    # 不收的变体
          "36006_00000": floor(3621), "36007_00001": floor(3622), "36008_00000": floor(3623)}
PC = {"event_dungeon": {9: {"_id": 9, "_instanceId": 109}}, "dgn_instance_info": {109: {"_id": 109}}, "dgn_break_box": {},
      "dgn_section_info": {s: {"_id": s, "_secType": 1, "_resultId": s, "_ap_ticket": 40} for s in SECTIONS}, "dgn_result": {s: {"_id": s} for s in SECTIONS},
      "mob_group": {g: {"_id": g, "_skin": "oc000_%d" % g} for g in range(3601, 3624)}}


def build():
    return P.build(SOURCE, {"stre_701": {"TileDatas": {}}}, PC)


def test_every_difficulty_gets_its_own_floors_and_enemies():
    texts, rows = build()
    assert sorted(texts) == sorted(["36041_00001", "36042_00000", "36011_00001", "36011_00002", "36012_00000", "36021_00001", "36022_00000", "36031_00001", "36032_00000"])
    easy, normal = (DF.parse(texts[n]) for n in ("36041_00001", "36011_00001"))
    assert [(i["sid"], *f["chars"]) for f in (easy, normal) for i in DF.interacts(f)] == [(360403622, "oc000_3622"), (360103601, "oc000_3601")]
    assert {i["sid"] for t in texts.values() for i in DF.interacts(DF.parse(t))} == {r["_id"] for r in rows["mob_group"]}


def test_rows_keep_the_pc_values_but_for_the_columns_that_differ():
    rows = build()[1]
    assert [(r["_id"], r["_instanceId"]) for r in rows["event_dungeon"]] == [(2009, 109)] and [r["_id"] for r in rows["dgn_instance_info"]] == [109]
    assert {(r["_ap_ticket"], r["_secType"], r["_campingScenes"]) for r in rows["dgn_section_info"]} == {(40, 0, "21")}
    assert [r["_id"] for r in rows["dgn_result"]] == sorted(SECTIONS)


def test_numbers_do_not_meet_the_mobile_ones():
    own = {n for section, pair in DF.SECTIONS.items() if section not in P.SECTIONS for n in pair}
    assert not own & {n for pair in P.SECTIONS.values() for n in pair} and all(DF.SECTIONS[s] == pair for s, pair in P.SECTIONS.items())


def test_the_server_offers_the_same_difficulties_and_knows_every_enemy_group():
    assert [ED.SECTIONS[100 + pc] for pc in P.DUNGEONS] == [list(sections) for sections in P.DUNGEONS.values()]
    assert set(ED.SECTIONS) & set(ED.PORTED) == {100 + pc for pc in P.DUNGEONS}
    used = {3601: range(3601, 3608), 3602: range(3608, 3615), 3603: range(3615, 3622), 3604: (3622, 3623)}                     # PC 楼层上的
    assert {P.group(s, g) for s, groups in used.items() for g in groups} == {int(g) for g in DB.rules() if int(g) > P.group(1, 0)}


def test_no_free_chests_and_a_clear_reward_on_every_difficulty():
    assert all(DL.rules()["anchors"][str(s)] == {"count": 0} and DR.rules()["clear"][str(s)] for s in P.DUNGEONS[9])
