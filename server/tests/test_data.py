"""data.py 的测试：地区版本按 _id 逐行覆盖、追加。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.data import Design                                     # noqa: E402


def write(d, name, rows):
    (d / (name + ".json")).write_text(json.dumps(rows), encoding="utf-8")


def test_overlays(tmp_path):
    write(tmp_path, "quest", [{"_id": 1, "_lv": 1}, {"_id": 2, "_lv": 2}])
    write(tmp_path, "quest_JAPAN", [{"_id": 2, "_lv": 20}, {"_id": 3, "_lv": 3}])
    write(tmp_path, "text", [{"_id": 1, "_text": "中"}, {"_id": 2, "_text": "简"}])
    write(tmp_path, "text_jp", [{"_id": 1, "_text": "日"}])
    write(tmp_path, "store", [{"_id": 5}])
    write(tmp_path, "role", [{"_id": 1, "v": "base"}])
    write(tmp_path, "role_jp", [{"_id": 1, "v": "jp"}])
    write(tmp_path, "role_JAPAN", [{"_id": 1, "v": "JAPAN"}])
    d = Design(str(tmp_path))
    assert d.row("role", 1)["v"] == "JAPAN"                        # 叠加顺序：基础 → _jp → _JAPAN
    assert d.table("quest") == {1: {"_id": 1, "_lv": 1}, 2: {"_id": 2, "_lv": 20}, 3: {"_id": 3, "_lv": 3}}
    assert d.row("text", 1)["_text"] == "日" and d.row("text", 2)["_text"] == "简"
    assert d.table("store") == {5: {"_id": 5}} and d.row("store", 6) is None
