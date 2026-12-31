"""改安装包：登录画面默认填的用户名和密码要清空。"""
import importlib.util
import os
import struct

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "..", "..", "patch_apk.py")


def load():
    pytest.importorskip("UnityPy")
    spec = importlib.util.spec_from_file_location("patch_apk", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def text(value):
    data = value.encode()
    return struct.pack("<i", len(data)) + data + bytes(-len(data) % 4)


def test_blank_login_clears_the_two_names_and_keeps_the_rest():
    head = bytes(28) + text("login")
    tail = text("other") + struct.pack("<i", 7)
    raw = head + text("someone1") + text("123") + tail
    assert load().blank_login(raw) == head + text("") + text("") + tail


def test_blank_login_stops_on_an_unexpected_layout():
    with pytest.raises(SystemExit):
        load().blank_login(bytes(28) + text("login") + struct.pack("<i", 9999) + bytes(16))
