"""design/event_spots.py：只改放错的地点，表换了版本就停。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import event_spots as ES  # noqa: E402


def rows():
    return [{"_id": i, "_npc_id": old, "_quest_id": 1} for i, (old, _) in ES.SPOTS.items()] + [{"_id": 1, "_npc_id": 9114, "_quest_id": 2}]


def test_only_the_misplaced_spots_move_and_running_twice_changes_nothing():
    r = rows()
    assert ES.convert(r) == len(ES.SPOTS)
    assert {x["_id"]: x["_npc_id"] for x in r} == {**{i: new for i, (_, new) in ES.SPOTS.items()}, 1: 9114}
    assert ES.convert(r) == 0


@pytest.mark.parametrize("break_it", [lambda r: r.pop(0), lambda r: r[0].update(_npc_id=1)])
def test_stops_when_the_table_is_not_the_expected_one(break_it):
    r = rows()
    break_it(r)
    with pytest.raises(SystemExit):
        ES.convert(r)
