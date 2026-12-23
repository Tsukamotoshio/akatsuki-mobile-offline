"""TitanStack 消息体（protobuf 线格式）的编解码。

titan.Client（每个帧的包体）：
  1 cmd（varint，上行带、下行不带） 11 登录请求 {1 用户名, 2 密码, 3 json}
  12 登录应答 {1 成功, 2 错误码}    13 排队应答 {1 状态, 2 位置, 3 等待}    31 Rpc（可重复）
rpc.Rpc：
  1 index（模块哈希，sint32 zigzag）  11 uint32 桶  12 uint64 桶  14 string 桶  15 sint32 桶（zigzag）
每个"桶"对应方法签名里的一个参数，是一条子消息 {1: 值…}；数值打包（packed），字符串逐个写。
空桶也要写出来占位，否则客户端按下标取参数会错位。
"""
from dataclasses import dataclass


def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7


def _zz(n: int) -> int:
    return (n << 1) ^ (n >> 63)


def _unzz(v: int) -> int:
    return (v >> 1) ^ -(v & 1)


def _field(fieldno: int, b: bytes) -> bytes:
    """长度前缀字段（wire 2）。"""
    return _varint(fieldno << 3 | 2) + _varint(len(b)) + b


def _vfield(fieldno: int, v: int) -> bytes:
    return _varint(fieldno << 3) + _varint(v)


def _fields(buf: bytes):
    """一条消息 → [(字段号, 值)]；只有 varint 和长度前缀两种 wire 类型。"""
    out, pos = [], 0
    while pos < len(buf):
        key, pos = _read_varint(buf, pos)
        if key & 7 == 0:
            v, pos = _read_varint(buf, pos)
        else:
            ln, pos = _read_varint(buf, pos)
            v, pos = buf[pos:pos + ln], pos + ln
        out.append((key >> 3, v))
    return out


def _nums(payload: bytes) -> list[int]:
    out = []
    for f, v in _fields(payload):
        if isinstance(v, int):                  # 逐个写的
            out.append(v)
        else:                                   # packed
            pos = 0
            while pos < len(v):
                x, pos = _read_varint(v, pos)
                out.append(x)
    return out


@dataclass(frozen=True)
class Rpc:
    """一次 RPC 调用：模块哈希 + 四种参数桶（每个桶是一个参数）。"""
    index: int
    u32: tuple = ()
    u64: tuple = ()
    s32: tuple = ()
    strs: tuple = ()

    @classmethod
    def make(cls, index, u32=(), u64=(), s32=(), strs=()) -> "Rpc":
        t = lambda bs: tuple(tuple(b) for b in bs)
        return cls(index, t(u32), t(u64), t(s32), t(strs))

    def encode(self) -> bytes:
        num = lambda vals, f: _field(1, b"".join(_varint(f(v)) for v in vals)) if vals else b""
        out = [_vfield(1, _zz(self.index))]
        # 无符号桶按位宽取模：服务器有意发负数（如角色栏位的 cur - 800），客户端按 (int) 还原
        out += [_field(11, num(b, lambda v: v & 0xFFFFFFFF)) for b in self.u32]
        out += [_field(12, num(b, lambda v: v & 0xFFFFFFFFFFFFFFFF)) for b in self.u64]
        out += [_field(15, num(b, _zz)) for b in self.s32]
        out += [_field(14, b"".join(_field(1, s.encode("utf-8")) for s in b)) for b in self.strs]
        return b"".join(out)

    @classmethod
    def decode(cls, buf: bytes) -> "Rpc":
        index, u32, u64, s32, strs = 0, [], [], [], []
        for f, v in _fields(buf):
            if f == 1:
                index = _unzz(v)
            elif f == 11:
                u32.append(tuple(_nums(v)))
            elif f == 12:
                u64.append(tuple(_nums(v)))
            elif f == 15:
                s32.append(tuple(_unzz(x) for x in _nums(v)))
            elif f == 14:
                strs.append(tuple(s.decode("utf-8") for _, s in _fields(v)))
        return cls(index, tuple(u32), tuple(u64), tuple(s32), tuple(strs))


@dataclass(frozen=True)
class Login:
    username: str
    password: bytes
    json_data: str


@dataclass(frozen=True)
class ClientMsg:
    """上行包体：登录请求或若干 RPC。"""
    login: Login | None
    rpcs: tuple


def decode_client(body: bytes) -> ClientMsg:
    login, rpcs = None, []
    for f, v in _fields(body):
        if f == 11:
            lf = dict(_fields(v))
            login = Login(lf.get(1, b"").decode("utf-8"), lf.get(2, b""), lf.get(3, b"").decode("utf-8"))
        elif f == 31:
            rpcs.append(Rpc.decode(v))
    return ClientMsg(login, tuple(rpcs))


def encode_rpcs(rpcs) -> bytes:
    """下行包体。注意客户端每个帧只执行第一条 RPC（on_message 里 dispatch(msg.rpc_pack[0])），
    要发多条就每条一个帧，一个包体里只放一条。"""
    return b"".join(_field(31, r.encode()) for r in rpcs)


def encode_login(username: str, password: bytes) -> bytes:
    """登录请求（测试用：平时是客户端发的）。"""
    return _field(11, _field(1, username.encode("utf-8")) + _field(2, password))


def encode_login_reply(success: bool, errno: int = 0) -> bytes:
    return _field(12, _vfield(1, int(success)) + _vfield(2, errno))


def encode_queue_reply(status: int, position: int = 0, wait: int = 0) -> bytes:
    return _field(13, _vfield(1, status) + _vfield(2, position) + _vfield(3, wait))
