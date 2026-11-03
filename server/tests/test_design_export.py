"""design/export.py 的读表逻辑（不需要游戏资源和 UnityPy）。"""
import json
import os
import struct
import sys

import pytest

JPM = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(JPM, "design"))
import export as E                                                 # noqa: E402

FIELDS = [["_name", "s", None], ["_flags", "?", 2], ["_size", "B", None], ["_hp", "f", None], ["_id", "i", None]]


def table(rows):
    out = struct.pack("<II", 1687222754, len(rows))
    for name, flags, size, hp, rid in rows:
        b = name.encode("utf-8")
        out += struct.pack("<H", len(b)) + b + struct.pack("<??Bfi", *flags, size, hp, rid)
    return out


def test_read_table():
    raw = table([("ロイド", (True, False), 3, 1.5, 1), ("", (False, False), 0, 0.0, 2)])
    assert E.read_table(raw, FIELDS) == [
        {"_name": "ロイド", "_flags": [True, False], "_size": 3, "_hp": 1.5, "_id": 1},
        {"_name": "", "_flags": [False, False], "_size": 0, "_hp": 0.0, "_id": 2}]


def test_leftover_bytes_raise():
    with pytest.raises(ValueError, match="没读完"):
        E.read_table(table([("a", (1, 0), 1, 1.0, 1)]) + b"\0", FIELDS)


def test_schema_is_valid():
    with open(E.SCHEMA, encoding="utf-8") as f:
        schema = json.load(f)
    assert len(schema) > 150
    for name, fields in schema.items():
        for field, code, n in fields:
            assert code == "s" or struct.calcsize(code), (name, field)
            assert n is None or n > 0, (name, field)
