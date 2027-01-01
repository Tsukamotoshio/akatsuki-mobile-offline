"""design/tutorial_skip.py：挡住操作的教学都有「Skip」，只是提示的没有，原来的分组不动。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import pack, tutorial_skip as TS  # noqa: E402

TEXT = "ESCNOWORKID\r\n9001\r\n9004\r\nEND\r\nNEEDSKIPQID\r\n9010,9072\r\n9018\r\n9041\r\nEND\r\nSKIPMOBID\r\n129\r\nEND\r\n"


def test_guides_that_block_the_screen_get_a_button_and_hints_do_not():
    rules = {"9018": {"after": [102], "until": 201}, "9004": {"after": [9018], "until": 201}, "9072": {"after": [9010]}, "9001": {"after": [101], "until": 102},
             "9041": {"after": [106], "show": 40}, "9080": {"after": [9004], "show": 40}, "9078": {"after": [9080], "until": 9080}}
    text, added, dropped = TS.convert(TEXT, rules)
    assert (added, dropped) == ([9001, 9004], [9041])
    assert text == TEXT.replace("9018\r\n9041\r\nEND", "9018\r\n9001\r\n9004\r\nEND")
    assert TS.convert(text, rules) == (text, [], [])


def test_the_file_is_stored_inverted_and_backwards():
    assert pack.code(TEXT.encode())[-1] == 255 - ord("E")
    assert pack.code(pack.code(TEXT.encode())).decode() == TEXT
