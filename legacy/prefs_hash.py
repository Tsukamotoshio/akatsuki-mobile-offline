"""
反推 Unity PlayerPrefs 在 Windows 注册表里的键名后缀 `<key>_h<无符号十进制>`。

为什么要这个：
    游戏自带的"自动战斗"开关存在 PlayerPrefs 的 `<uid>_BattleAiMode` 里，
    打开之后我方单位也会走 AIState（EntrustAISituation），服务器就能通过
    RequestAction(111) 把整场战斗推完，不需要玩家点鼠标。
    直接写注册表比改 DLL 干净（等价于玩家自己点了一下 AI 按钮，还能随时关掉）。

做法：注册表里已经有一堆现成键名，拿它们当测试向量，试遍常见哈希。

用法：
    uv run python prefs_hash.py              # 自检
    uv run python prefs_hash.py <key>        # 算完整键名
"""
import struct
import sys

# 从注册表抄下来的 (原名, 后缀数字)
KNOWN = [
    ("Screenmanager Resolution Width", 182942802),
    ("Screenmanager Resolution Height", 2627697771),
    ("BgmVolume", 362709765),
    ("SfxVolume", 2396520096),
    ("switch_lang_TW", 3345347728),
    ("hotkey", 1570051105),
    ("QualityLevel", 4026849054),
    ("VoiceVolume", 3428238011),
    ("Sound", 231353798),
    ("AmbientMuted", 210684560),
]


def _md4(data: bytes) -> bytes:
    def lrot(v, n):
        return ((v << n) | (v >> (32 - n))) & 0xFFFFFFFF

    msg = bytearray(data)
    ml = len(data) * 8
    msg.append(0x80)
    while len(msg) % 64 != 56:
        msg.append(0)
    msg += struct.pack("<Q", ml)

    a, b, c, d = 0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476
    for off in range(0, len(msg), 64):
        x = list(struct.unpack("<16I", msg[off:off + 64]))
        aa, bb, cc, dd = a, b, c, d
        f = lambda p, q, r: (p & q) | (~p & r)
        g = lambda p, q, r: (p & q) | (p & r) | (q & r)
        h = lambda p, q, r: p ^ q ^ r
        for i, s in zip(range(16), [3, 7, 11, 19] * 4):
            a = lrot((a + f(b, c, d) + x[i]) & 0xFFFFFFFF, s)
            a, b, c, d = d, a, b, c
        for i, s in zip(range(16), [3, 5, 9, 13] * 4):
            k = (i % 4) * 4 + i // 4
            a = lrot((a + g(b, c, d) + x[k] + 0x5A827999) & 0xFFFFFFFF, s)
            a, b, c, d = d, a, b, c
        order = [0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15]
        for i, s in zip(range(16), [3, 9, 11, 15] * 4):
            a = lrot((a + h(b, c, d) + x[order[i]] + 0x6ED9EBA1) & 0xFFFFFFFF, s)
            a, b, c, d = d, a, b, c
        a = (a + aa) & 0xFFFFFFFF
        b = (b + bb) & 0xFFFFFFFF
        c = (c + cc) & 0xFFFFFFFF
        d = (d + dd) & 0xFFFFFFFF
    return struct.pack("<4I", a, b, c, d)


def _djb2_be(s):
    h = 5381
    for ch in s:
        h = ((h * 33) + ch) & 0xFFFFFFFF
    return h


def _djb2_xor(s):
    h = 5381
    for ch in s:
        h = ((h * 33) ^ ch) & 0xFFFFFFFF
    return h


def _sdbm(s):
    h = 0
    for ch in s:
        h = (ch + (h << 6) + (h << 16) - h) & 0xFFFFFFFF
    return h


def _fnv1(s):
    h = 0x811C9DC5
    for ch in s:
        h = ((h * 0x01000193) & 0xFFFFFFFF) ^ ch
    return h


def _fnv1a(s):
    h = 0x811C9DC5
    for ch in s:
        h = ((h ^ ch) * 0x01000193) & 0xFFFFFFFF
    return h


def _java(s):
    h = 0
    for ch in s:
        h = ((h * 31) + ch) & 0xFFFFFFFF
    return h


def _md4_le(s):
    return struct.unpack("<I", _md4(s)[:4])[0]


def _md4_be(s):
    return struct.unpack(">I", _md4(s)[:4])[0]


def _md4_le_tail(s):
    return struct.unpack("<I", _md4(s)[12:])[0]


def _md4_be_tail(s):
    return struct.unpack(">I", _md4(s)[12:])[0]


CANDIDATES = {
    "djb2_be": _djb2_be,
    "djb2_xor": _djb2_xor,
    "sdbm": _sdbm,
    "fnv1": _fnv1,
    "fnv1a": _fnv1a,
    "java31": _java,
    "md4_le": _md4_le,
    "md4_be": _md4_be,
    "md4_le_tail": _md4_le_tail,
    "md4_be_tail": _md4_be_tail,
}


def main():
    if len(sys.argv) > 1:
        key = sys.argv[1]
        for name, fn in CANDIDATES.items():
            print(f"{name:14s} {key}_h{fn(key.encode('utf-8'))}")
        return 0

    for name, fn in CANDIDATES.items():
        hit = sum(1 for k, v in KNOWN if fn(k.encode("utf-8")) == v)
        print(f"{name:14s} {hit}/{len(KNOWN)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
