"""按需读的设计表和合并重复值的数据文件：读出来和 JSON 一样。"""
import io
import json

import pytest

from server import rowfile
from server.data import Design

BASE = [{"_id": 3, "a": [1, 2], "s": "三"}, {"_id": 1, "a": [], "s": ""}, {"_id": 2, "b": None}]
OVER = [{"_id": 1, "a": [9], "s": "x"}, {"_id": 7, "a": [], "s": "y"}]


@pytest.mark.parametrize("packed", [("t",), ("t_JAPAN",), ("t", "t_JAPAN")])
def test_design_reads_the_same_rows_in_the_same_order(tmp_path, packed):
    plain, small = tmp_path / "plain", tmp_path / "small"
    for folder in (plain, small):
        folder.mkdir()
        for name, rows in (("t", BASE), ("t_JAPAN", OVER)):
            if folder is small and name in packed:
                (folder / (name + rowfile.EXT)).write_bytes(rowfile.dump(rows))
            else:
                (folder / (name + ".json")).write_text(json.dumps(rows), encoding="utf-8")
    want, got = Design(str(plain)).table("t"), Design(str(small)).table("t")
    assert list(got.items()) == list(want.items()) and list(got.values()) == list(want.values())
    assert list(got) == list(want) and len(got) == len(want) and 7 in got and 8 not in got and got.get(8) is None
    assert got[1] is got[1] and got[1] == OVER[0]


def test_whole_file_round_trip_shares_equal_values(tmp_path):
    data = {"1": {"x": [], "y": 1, "z": 1.0}, "2": {"x": [], "y": True, "z": [1, True]}}
    path = tmp_path / "d.json"
    path.write_bytes(rowfile.dump_whole(data))
    with open(path, encoding="utf-8") as f:
        got = rowfile.json_load(f)
    assert repr(got) == repr(data) and got["1"]["x"] is got["2"]["x"]


def test_plain_json_still_loads():
    assert rowfile.json_load(io.StringIO('{"a": 1}')) == {"a": 1}
