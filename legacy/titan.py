"""
晓之轨迹（Titan 协议）编解码：RC4 + 4字节头 + protobuf。

协议要点（来自反编译的 TitanStack / TitanUtil）：
  传输 : TCP
  加密 : RC4，收发各一条独立密钥流，从头到尾连续；连头部一起加密
  帧头 : [0] 校验和 = ((type*3 + size) % 30) ^ 92
         [1] 消息类型
         [2..3] 包体长度，大端 uint16
  包体 : protobuf（protobuf-net 生成）
  类型 : 121 登录/登录应答, 122 排队, 131 RPC
"""
import struct

# ---- 来自 TitanStack/NetCore.cs:37-39 ----
KEY_C2S = bytes([222, 49, 181, 25, 122, 248, 4, 44])   # 客户端 -> 服务端
KEY_S2C = bytes([90, 184, 98, 252, 21, 9, 125, 62])    # 服务端 -> 客户端

MSG_LOGIN = 121
MSG_QUEUE = 122
MSG_RPC = 131

CHKSUM_MOD = 30
CHKSUM_KEY = 92


class RC4:
    """与 TitanUtil/RC4.cs 完全一致的实现（标准 RC4）。"""

    def __init__(self, key: bytes):
        self.s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + self.s[i] + key[i % len(key)]) & 0xFF
            self.s[i], self.s[j] = self.s[j], self.s[i]
        self.x = 0
        self.y = 0

    def crypt(self, data: bytes) -> bytes:
        s = self.s
        x, y = self.x, self.y
        out = bytearray(len(data))
        for n, ch in enumerate(data):
            x = (x + 1) & 0xFF
            y = (y + s[x]) & 0xFF
            s[x], s[y] = s[y], s[x]
            out[n] = ch ^ s[(s[x] + s[y]) & 0xFF]
        self.x, self.y = x, y
        return bytes(out)


def make_header(msg_type: int, size: int) -> bytes:
    chk = (((msg_type * 3 + size) % CHKSUM_MOD) ^ CHKSUM_KEY) & 0xFF
    return bytes([chk, msg_type, (size >> 8) & 0xFF, size & 0xFF])


def frame(msg_type: int, body: bytes, rc4: RC4) -> bytes:
    """打包成一个完整的加密帧。

    ⚠️ 帧头[2..3]是**16 位长度域**——包体绝不能超 65535 字节：超了长度被
    截断、而校验和仍按完整长度算 → 客户端读走截断字节后校验失败，且此后
    RC4 流收发偏移永久错位（"invalid header checksum" 刷屏 + 所有子系统
    卡同步，2026-10-12 深夜9 背包 2001 石英实机实锤）。这里硬拦截：抛异常
    → on_rpc 记 "! 处理 ... 出错" → 只丢这一包，不污染整条流。
    """
    if len(body) > 0xFFFF:
        raise ValueError(
            "帧体 %d 字节 > 65535（16 位长度域会截断→RC4 流错位），"
            "请改用分包发送" % len(body))
    return rc4.crypt(make_header(msg_type, len(body)) + body)


# --------------------------------------------------------------------------
# protobuf 基础
# --------------------------------------------------------------------------

def varint(n: int) -> bytes:
    if n < 0:
        n += 1 << 64
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def read_varint(buf: bytes, pos: int):
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7


def zz32(n: int) -> int:
    return ((n << 1) ^ (n >> 31)) & 0xFFFFFFFF


def unzz(v: int) -> int:
    return (v >> 1) ^ -(v & 1)


def tag(field: int, wire: int) -> bytes:
    return varint((field << 3) | wire)


def f_varint(field: int, v: int) -> bytes:
    return tag(field, 0) + varint(v)


def f_bytes(field: int, b: bytes) -> bytes:
    return tag(field, 2) + varint(len(b)) + b


def _bucket(field: int, payload: bytes) -> bytes:
    """一个参数桶：Rpc 的某个 repeated 子消息字段。空桶也要写出来占位，否则下标会错位。"""
    return tag(field, 2) + varint(len(payload)) + payload


def bucket_uint32(values) -> bytes:
    """Rpc.UInt32 { 1:args }，packed repeated uint32。"""
    inner = b"".join(varint(v & 0xFFFFFFFF) for v in values)
    return f_bytes(1, inner) if values else b""


def bucket_uint64(values) -> bytes:
    inner = b"".join(varint(v & 0xFFFFFFFFFFFFFFFF) for v in values)
    return f_bytes(1, inner) if values else b""


def bucket_sint32(values) -> bytes:
    inner = b"".join(varint(zz32(v)) for v in values)
    return f_bytes(1, inner) if values else b""


def bucket_strings(values) -> bytes:
    """Rpc.String { 1:args }，repeated bytes，不打包。"""
    out = bytearray()
    for s in values:
        b = s.encode("utf-8") if isinstance(s, str) else s
        out += f_bytes(1, b)
    return bytes(out)


def parse_message(buf: bytes):
    """把一条 protobuf 消息解析成 {字段号: [(wire, 值)]}。"""
    pos = 0
    fields = {}
    n = len(buf)
    while pos < n:
        key, pos = read_varint(buf, pos)
        field, wire = key >> 3, key & 7
        if wire == 0:
            v, pos = read_varint(buf, pos)
        elif wire == 1:
            v = buf[pos:pos + 8]; pos += 8
        elif wire == 2:
            ln, pos = read_varint(buf, pos)
            v = buf[pos:pos + ln]; pos += ln
        elif wire == 5:
            v = buf[pos:pos + 4]; pos += 4
        else:
            raise ValueError(f"unsupported wire type {wire}")
        fields.setdefault(field, []).append((wire, v))
    return fields


def _nums(entries):
    """把 [(wire,值)] 展平成整数列表；同时兼容 packed 和逐元素两种写法。"""
    out = []
    for wire, v in entries:
        if wire == 0:
            out.append(v)
        elif wire == 2:
            p = 0
            while p < len(v):
                x, p = read_varint(v, p)
                out.append(x)
    return out


def _blobs(entries):
    return [v for wire, v in entries if wire == 2]


# --------------------------------------------------------------------------
# titan.Client
# --------------------------------------------------------------------------

def encode_client_login_reply(success: bool, errno: int = 0) -> bytes:
    inner = f_varint(1, 1 if success else 0) + f_varint(2, errno)
    return f_bytes(12, inner)


def encode_client_queue_reply(status: int, index: int = 0, wait_time: int = 0) -> bytes:
    inner = f_varint(1, status) + f_varint(2, index) + f_varint(3, wait_time)
    return f_bytes(13, inner)


def encode_client_rpc(rpc: bytes) -> bytes:
    return f_bytes(31, rpc)


def parse_client(buf: bytes):
    """解析 titan.Client，返回 (cmd, login, rpc_list)。"""
    f = parse_message(buf)
    cmd = f.get(1, [(0, 0)])[0][1]
    login = None
    if 11 in f:
        lf = parse_message(f[11][0][1])
        login = {
            "username": lf.get(1, [(2, b"")])[0][1].decode("utf-8", "replace"),
            "password": lf.get(2, [(2, b"")])[0][1],
            "json_data": lf.get(3, [(2, b"")])[0][1].decode("utf-8", "replace"),
        }
    rpcs = [parse_rpc(v) for wire, v in f.get(31, []) if wire == 2]
    return cmd, login, rpcs


# --------------------------------------------------------------------------
# rpc.Rpc
# Rpc { 1:index(sint32,zigzag) 2:uid  11:uint32[] 12:uint64[] 13:double[]
#       14:string[] 15:sint32[] 16:sint64[] }
# 注意 11/12/13/14/15/16 的顺序：11=uint32, 12=uint64, 13=double,
# 14=string, 15=sint32, 16=sint64（和声明顺序不同）
# --------------------------------------------------------------------------

def encode_rpc(index: int, uint32=None, uint64=None, sint32=None, strings=None) -> bytes:
    """uint32/uint64/sint32/strings 都是"桶列表"，每个桶对应方法签名里的一个参数。"""
    out = bytearray()
    out += f_varint(1, zz32(index))
    for bucket in (uint32 or []):
        out += _bucket(11, bucket_uint32(bucket))
    for bucket in (uint64 or []):
        out += _bucket(12, bucket_uint64(bucket))
    for bucket in (sint32 or []):
        out += _bucket(15, bucket_sint32(bucket))
    for bucket in (strings or []):
        out += _bucket(14, bucket_strings(bucket))
    return bytes(out)


def parse_rpc(buf: bytes):
    f = parse_message(buf)
    index = unzz(f[1][0][1]) if 1 in f else 0
    return {"index": index, "uid": _blobs(f.get(2, [])), "raw": f}


def rpc_buckets(rpc):
    """返回 (uint32桶, uint64桶, sint32桶, string桶)。"""
    f = rpc["raw"]

    def buckets(field, kind):
        out = []
        for wire, v in f.get(field, []):
            if wire != 2:
                continue
            inner = parse_message(v)
            entries = inner.get(1, [])
            if kind == "str":
                out.append([b.decode("utf-8", "replace") for w, b in entries if w == 2])
            else:
                nums = _nums(entries)
                # field 15 是 sint32：protobuf 里存的是 zigzag 编码，必须还原。
                # 不还原的话数值会翻倍、负数会变正（客户端发的 6 会被读成 12）。
                out.append([unzz(x) for x in nums] if kind == "sint" else nums)
        return out

    return (buckets(11, "num"), buckets(12, "num"), buckets(15, "sint"), buckets(14, "str"))
