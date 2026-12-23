"""design/font_tc.py：给繁中点阵字库补字（合成的小字库，不读游戏文件）。"""
import importlib.util
import os
import struct

PATH = os.path.join(os.path.dirname(__file__), "..", "..", "design", "font_tc.py")
spec = importlib.util.spec_from_file_location("font_tc", PATH)
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)

W = 8


def atlas(*blocks):
    """8×8 的图，blocks 是 (x, y, 宽, 高, 值)。"""
    pixels = bytearray(W * W)
    for x, y, w, h, v in blocks:
        for line in range(h):
            pixels[(y + line) * W + x:(y + line) * W + x + w] = bytes([v]) * w
    return pixels


def test_glyphs_read_back_the_same_and_the_uv_offset_moves_them_down():
    glyphs = {65: (1, 2, 3, 4, 0, 5, 6, 15), 0x6F22: (2, 2, 3, 3, 1, 1, 4, 15, 7, -1)}
    name = b"font_0\0\0"
    raw = bytes(44) + struct.pack("<4f", 0, -0.25, 1, 1) + struct.pack("<5i", 30, 23, W, W, 6) + name + F.write_glyphs(glyphs) + b"tail"
    head, start, end, read = F.read_font(raw)
    assert head == (30, W, W) and raw[end:] == b"tail" and raw[:start].endswith(name)
    assert read == {c: (g[0], g[1] + 2, *g[2:]) for c, g in glyphs.items()}


def test_missing_glyphs_are_copied_with_their_pixels_and_line_up():
    han, kana = 0x6F22, 0x3042
    mine = {han: (0, 0, 3, 3, 1, 2, 4, 15)}
    pixels = atlas((0, 0, 3, 3, 9))
    other = {han: (0, 0, 3, 3, 0, 4, 4, 15), kana: (4, 4, 2, 2, 0, 5, 3, 15)}
    added = F.extend(mine, pixels, W, [(other, atlas((4, 4, 2, 2, 7)))])
    assert added == [kana]
    x, y, w, h, ox, oy, advance, _ = mine[kana]
    assert (w, h, ox, oy, advance) == (2, 2, 1, 3, 3)                 # 共有的「漢」差 (+1, −2)
    assert y >= 3 and pixels[y * W + x] == pixels[(y + 1) * W + x + 1] == 7
    assert pixels[:3] == bytes([9] * 3)                               # 原来的字没动


def test_when_the_atlas_is_full_kana_go_first_and_the_rest_are_left_out():
    mine = {0x6F22: (0, 0, 3, 3, 0, 0, 4, 15)}
    other = {c: (0, 0, 7, 4, 0, 0, 4, 15) for c in (0x4E02, 0x3042)}
    assert F.extend(mine, atlas(), W, [(other, atlas())]) == [0x3042]
    assert 0x4E02 not in mine


def test_flip_twice_is_the_original():
    data = bytes(range(64))
    assert F.flip(data, W)[:W] == data[-W:] and F.flip(F.flip(data, W), W) == data
