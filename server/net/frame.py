"""TitanStack 的帧：包头 + 包体，整条字节流再用 RC4 加密（每个方向一条密钥流，从连接开始连续不断）。

手游 1.1.52 的包头是 6 字节：校验(1) + 消息类型(1) + 包体长度(4，大端)。
校验 = ((类型 × 3 + 长度) % 30) ^ 92。
"""
import struct

KEY_C2S = bytes([222, 49, 181, 25, 122, 248, 4, 44])     # 客户端 → 服务器
KEY_S2C = bytes([90, 184, 98, 252, 21, 9, 125, 62])      # 服务器 → 客户端

MSG_LOGIN = 121
MSG_QUEUE = 122
MSG_RPC = 131

HEADER = struct.Struct(">BBI")


class FrameError(ValueError):
    """包头校验不对：RC4 流已经错位，这条连接只能断开。"""


class RC4:
    def __init__(self, key: bytes):
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) & 0xFF
            s[i], s[j] = s[j], s[i]
        self._s, self._x, self._y = s, 0, 0

    def crypt(self, data: bytes) -> bytes:
        s, x, y = self._s, self._x, self._y
        out = bytearray(len(data))
        for k, b in enumerate(data):
            x = (x + 1) & 0xFF
            y = (y + s[x]) & 0xFF
            s[x], s[y] = s[y], s[x]
            out[k] = b ^ s[(s[x] + s[y]) & 0xFF]
        self._x, self._y = x, y
        return bytes(out)


def checksum(mtype: int, size: int) -> int:
    return ((mtype * 3 + size) % 30) ^ 92


class FrameDecoder:
    """收方向：喂进密文，吐出完整的 (消息类型, 包体)。"""

    def __init__(self, key: bytes = KEY_C2S):
        self._rc4 = RC4(key)
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        self._buf += self._rc4.crypt(data)
        out = []
        while len(self._buf) >= HEADER.size:
            chk, mtype, size = HEADER.unpack_from(self._buf)
            if chk != checksum(mtype, size):
                raise FrameError("包头校验不对：%s" % bytes(self._buf[:HEADER.size]).hex())
            end = HEADER.size + size
            if len(self._buf) < end:
                break
            out.append((mtype, bytes(self._buf[HEADER.size:end])))
            del self._buf[:end]
        return out


class FrameEncoder:
    """发方向：组帧并接着这条 RC4 流加密。同一条流由调用方保证顺序。"""

    def __init__(self, key: bytes = KEY_S2C):
        self._rc4 = RC4(key)

    def encode(self, mtype: int, body: bytes) -> bytes:
        return self._rc4.crypt(HEADER.pack(checksum(mtype, len(body)), mtype, len(body)) + body)
