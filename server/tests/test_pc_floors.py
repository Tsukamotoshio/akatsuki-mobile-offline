"""design/pc_floors.py：PC 的楼层 json → 手游的楼层文本。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import dungeon_floors as DF  # noqa: E402
from design import pc_floors as P  # noqa: E402


def cell(x, y, walk=True, **it):
    out = {"IsMovable": walk, "TileId": {"x": x, "y": y}}
    return {**out, "Interact": {"ModelName": "empty", "Direction": 0, **it}} if it else out


def room(node, degree, *cells, name="stre_702", art="stre_701"):
    return {"SpaceId": node, "DataName": name + "_design", "Degree": degree, "RoomData": {"ArtTableName": art + "_art", "GridDatas": {str(n): c for n, c in enumerate(cells)}}}


DOOR = {"Kind": 5, "Uid": 105000131, "ModelName": "stre_01_gate", "IsNativeToken": False, "TriggerId": 0, "Loop": False, "NonInteractive": False, "DefaultOn": False, "LaunchId": 0}
ENEMY = {"Kind": 1, "Uid": 101000170, "MobId": 7}


def art(*turns):
    """美术文件：第 n 格上有一扇转了 turns[n] 度的门。"""
    return {"TileDatas": {"%d_0" % n: {"Datas": {"0": [{"ModuleName": "stre_01_tile", "EulerAngles": {"y": 45.0}}], "1": [{"ModuleName": "stre_01_gate", "EulerAngles": {"y": turn}}]}}
                          for n, turn in enumerate(turns)}}


def convert(*rooms, turns=(), **more):
    return DF.parse(P.convert(json.dumps({"Buildings": {str(n): r for n, r in enumerate(rooms)}}), {"stre_701": art(*turns)}, {7: "oc000_01", 70: "oc000_50"}, {5298: "obj029_01"}, **more))


@pytest.mark.parametrize("node, degree, here", [(0, 0, (4, 5)), (5, 0, (24, 25)), (0, 90, (5, 19)), (0, 180, (19, 18)), (0, 270, (18, 4)),
                                                (16, 0, (10, 1)), (25, 0, (30, 41)), (36, 0, (0, 11)), (42, 90, (21, 33))])
def test_cells_move_to_their_place_on_the_floor(node, degree, here):
    assert P.place(node, 0, 1, degree) == here


def test_a_corridor_joins_the_rooms_on_both_sides():
    left = {P.place(0, 15, y, 0) for y in range(16)}
    corridor = [P.place(37, x, 1, 0) for x in range(4)]
    right = {P.place(1, 0, y, 0) for y in range(16)}
    assert (corridor[0][0] - 1, corridor[0][1]) in left and (corridor[-1][0] + 1, corridor[-1][1]) in right


def test_a_room_uses_the_model_of_its_art_and_lists_only_cells_that_matter():
    floor = convert(room(5, 90, cell(0, 0), cell(1, 0, False), cell(2, 0, False, Kind=7, Uid=107000124, ModelName="obj036_01")))
    got, = floor["rooms"]
    assert (got["node"], got["room"], got["model"], got["rotate"], got["build_type"]) == (5, "stre_702", "stre_701", 90, 16)
    assert [c["walk"] for c in got["cells"]] == [True, False]
    assert convert(room(20, 0, cell(0, 0)))["rooms"][0]["build_type"] == 4


def test_things_on_the_floor_get_the_mobile_kinds():
    floor = convert(room(0, 90, cell(0, 0, **ENEMY), cell(1, 0, Kind=3, Uid=103000164, SalvageId=6001, ModelName="obj005_01", Direction=270), cell(2, 0, Kind=9, Uid=109000001),
                         cell(3, 0, Kind=12, Uid=112000179, BreakBoxId=5298), cell(4, 0, Kind=7, Uid=107000124, ModelName="obj036_01")), groups={7: 70})
    assert [(i["uid"], i["kind"], i["sid"], i["model"], i["dir"], i["params"]) for i in DF.interacts(floor)] == [
        (10100170, 1, 70, "empty", 0, []), (10200164, 2, 6001, "obj005_01", 270, ["0"]), (10500001, 5, 0, "empty", 0, []),
        (10600179, 6, 5298, "empty", 0, ["0"]), (10400124, 4, 0, "obj036_01", 0, ["0", "1", ""])]
    assert (floor["chars"], floor["items"]) == (["oc000_50"], ["obj005_01", "obj029_01", "obj036_01"])         # 破坏箱的模型要预载


def test_a_door_faces_the_way_the_room_art_says():
    floor = convert(room(0, 90, cell(0, 0, **DOOR), cell(1, 0, **DOOR), cell(2, 0, **{**DOOR, "IsNativeToken": True, "Direction": 180})), turns=(90.00001, 270.0))
    assert [(i["model"], i["dir"]) for i in DF.interacts(floor)] == [(P.GATE, 90), (P.GATE, 270), (P.GATE, 180)] and floor["items"] == [P.GATE]
    with pytest.raises(P.Unsupported):
        convert(room(0, 0, cell(5, 0, **DOOR)), turns=(0,))


def test_door_parameters_follow_the_pc_ones():
    seal = {**DOOR, "NonInteractive": True, "LaunchId": P.SEALED}
    floor = convert(room(0, 0, cell(0, 0, **DOOR), cell(1, 0, **seal), cell(2, 0, **{**DOOR, "Loop": True, "DefaultOn": True}), cell(3, 0, **ENEMY)), turns=(0, 0, 0))
    assert [i["params"] for i in DF.interacts(floor) if i["kind"] == 3] == [["0", "0", "1", "0"], ["0", "0", "0", "0"], ["0", "1", "1", "1"]]


@pytest.mark.parametrize("it", [{"Kind": 10, "Uid": 110000001}, {"Kind": 1, "Uid": 101000001, "MobId": 8}, {"Kind": 12, "Uid": 112000001, "BreakBoxId": 1},
                                {**DOOR, "TriggerId": 54501}, {**DOOR, "NonInteractive": True}, {**DOOR, "NonInteractive": True, "LaunchId": 12}, {**DOOR, "NonInteractive": True, "LaunchId": P.SEALED}])
def test_what_the_mobile_game_cannot_do_is_refused(it):
    with pytest.raises(P.Unsupported):
        convert(room(0, 0, cell(0, 0, **it)), turns=(0,))


def test_ground_only_a_teleporter_reached_is_joined_by_the_fewest_cells():
    plate = {"Kind": P.PLATE, "Uid": 104000001}
    floor = convert(room(0, 0, cell(0, 0, False, **plate), cell(1, 0), cell(4, 0), cell(5, 0, **plate), cell(5, 3, Kind=P.SWITCH, Uid=106000001), cell(9, 9)))
    walk = {(c["x"] - 4, c["y"] - 4) for c in floor["rooms"][0]["cells"] if c["walk"]}
    assert walk == {(x, 0) for x in range(6)} | {(5, 1), (5, 2), (5, 3), (9, 9)} and not DF.interacts(floor)


def test_a_room_the_mobile_game_has_keeps_its_own_ground():
    anchor = {"Kind": 13, "ModelName": "obj006_01"}
    cells = [cell(0, 0), cell(1, 0, **{**DOOR, "IsNativeToken": True}), cell(2, 0, Uid=113000001, **anchor), cell(3, 0, Uid=113000002, **anchor), cell(4, 0, **ENEMY)]
    floor = convert(room(0, 0, *cells), grids={"stre_701": {(3, 0), (5, 0)}})
    walk = {(c["x"] - 4, c["y"] - 4): (c["walk"], bool(c["interact"])) for c in floor["rooms"][0]["cells"]}
    assert walk == {(1, 0): (True, True), (3, 0): (True, True), (4, 0): (False, True), (5, 0): (True, False)}             # (2, 0) 的锚点走不到，不要；门照 PC 的
    assert floor["items"] == ["obj005_01", "obj006_01", "obj018_01"]
    with pytest.raises(P.Unsupported):
        convert(room(0, 0, cell(0, 0, Kind=9, Uid=109000001)), grids={"stre_701": {(1, 0)}})


def test_the_ground_of_a_room_is_the_one_most_mobile_floors_use():
    floors = [convert(room(node, turn, *(cell(x, 0) for x in xs))) for node, turn, xs in ((0, 0, (1, 2)), (5, 90, (1, 2)), (3, 180, (1,)), (17, 90, (0,)))]
    assert DF.grids(floors[:3]) == {"stre_701": {(1, 0), (2, 0)}} and DF.grids(floors[3:]) == {"stre_701": {(0, 0)}}
