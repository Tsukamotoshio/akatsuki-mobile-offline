"""design/manual_start.py：每场战斗从手动开始，连续战的后几战不动。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import manual_start as MS  # noqa: E402


def rows(*lines):
    return [{"_id": i, "_nextMobGroup": after, "_closeAiMode": off} for i, after, off in lines]


def test_every_battle_opens_in_manual_but_later_waves_keep_the_mode():
    base, japan = rows((1, 0, False), (2, 3, False), (3, 4, False), (4, 0, False), (5, 0, True), (6, 0, False)), rows((1, 6, False), (7, 0, False))
    assert MS.convert(base, japan) == 4
    assert {r["_id"]: r["_closeAiMode"] for r in base} == {1: True, 2: True, 3: False, 4: False, 5: True, 6: False}        # 6 是日服表里 1 的下一战
    assert all(r["_closeAiMode"] for r in japan)
    assert MS.convert(base, japan) == 0
