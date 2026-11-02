# -*- coding: utf-8 -*-
"""日服手游 ↔ PC 版游戏服（servers/game_server.py）之间的转换代理。

TitanStack 的发送方把"包头 + 包体"一起写进缓冲区，再把整条字节流用 RC4 加密
（上行 KeyC2S、下行 KeyS2C，每条连接从头开始、连续不断）。两边的差别在包头：
  手游 1.1.52：校验(1) + 类型(1) + 长度(4，大端) = 6 字节
  PC   1.9.6 ：校验(1) + 类型(1) + 长度(2，大端) = 4 字节
校验算法相同：((类型 × 3 + 长度) % 30) ^ 92。

所以代理对每个方向：解密一条 RC4 流 → 按来源格式切包 → 换包头 → 用另一条 RC4 流重新加密。
以后的消息改写（版本号、手游独有模块的空应答、Arena 签名、同号不同义的命令）也放在这里，
不改原作者的 servers/。

用法：
  python tools/jp_mobile/proxy.py [--listen 22710] [--upstream 127.0.0.1:22700]
local_server.py 下发给客户端的游戏服端口要指向 --listen。
"""
import argparse
import asyncio
import struct
import time

import rewrite as RW

KEY_C2S = bytes([222, 49, 181, 25, 122, 248, 4, 44])
KEY_S2C = bytes([90, 184, 98, 252, 21, 9, 125, 62])
CHKSUM_KEY, CHKSUM_MOD, TYPE_MUL = 92, 30, 3
PC_MAX = 0xFFFF
MOBILE = (6, ">I")          # 包头长度、长度字段格式
PC = (4, ">H")


class RC4:
    def __init__(self, key):
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) & 0xFF
            s[i], s[j] = s[j], s[i]
        self.s, self.x, self.y = s, 0, 0

    def crypt(self, data):
        s, x, y = self.s, self.x, self.y
        out = bytearray(len(data))
        for k, b in enumerate(data):
            x = (x + 1) & 0xFF
            y = (y + s[x]) & 0xFF
            s[x], s[y] = s[y], s[x]
            out[k] = b ^ s[(s[x] + s[y]) & 0xFF]
        self.x, self.y = x, y
        return bytes(out)


def checksum(mtype, size):
    return (((mtype * TYPE_MUL + size) % CHKSUM_MOD) ^ CHKSUM_KEY) & 0xFF


def log(text):
    print("%s %s" % (time.strftime("%H:%M:%S"), text), flush=True)


class Sink:
    """往一端发消息：按该端的包头格式组帧、用该方向连续的 RC4 流加密。
    下行转发和代理自己的代答共用手游那一端的 Sink，加锁保证顺序和密钥流一致。"""

    def __init__(self, writer, key, fmt):
        self.writer, self.enc, self.fmt = writer, RC4(key), fmt
        self.lock = asyncio.Lock()

    async def send(self, msgs):
        if not msgs:
            return
        out = bytearray()
        for mt, b in msgs:
            if self.fmt == PC and len(b) > PC_MAX:
                raise ValueError("包太大，PC 包头装不下：%d" % len(b))
            out += bytes([checksum(mt, len(b)), mt]) + struct.pack(self.fmt[1], len(b)) + b
        async with self.lock:
            self.writer.write(self.enc.crypt(bytes(out)))
            await self.writer.drain()


async def pump(reader, key, src, arrow, rewriter, sink, reply_sink=None):
    """从 reader 读 src 格式的流，逐条交给 rewriter 改写后经 sink 发出；
    rewriter 要直接回给来源方的代答（shared.replies）经 reply_sink 发回。"""
    dec = RC4(key)
    src_len, src_fmt = src
    buf = bytearray()
    while True:
        chunk = await reader.read(65536)
        if not chunk:
            return
        buf += dec.crypt(chunk)
        out = []
        while len(buf) >= src_len:
            chk, mtype = buf[0], buf[1]
            size = struct.unpack(src_fmt, bytes(buf[2:src_len]))[0]
            if chk != checksum(mtype, size):
                raise ValueError("%s 包头校验不对：%s" % (arrow, bytes(buf[:src_len]).hex()))
            if len(buf) < src_len + size:
                break
            body = bytes(buf[src_len:src_len + size])
            del buf[:src_len + size]
            out += rewriter.feed(mtype, body)
        await sink.send(out)
        if reply_sink is not None and RW.DEBUG:
            rewriter.shared.replies += RW.debug_injections()
        if reply_sink is not None and rewriter.shared.replies:
            replies, rewriter.shared.replies = rewriter.shared.replies, []
            await reply_sink.send(replies)


async def handle(cr, cw, upstream):
    tag = "%s:%d" % cw.get_extra_info("peername")[:2]
    host, port = upstream
    try:
        sr, sw = await asyncio.open_connection(host, port)
    except OSError as e:
        log("%s 连不上游戏服 %s:%d：%s" % (tag, host, port, e))
        cw.close()
        return
    log("%s 接通 → %s:%d" % (tag, host, port))
    say = lambda text: log("%s %s" % (tag, text))
    shared = RW.Shared()
    to_server, to_mobile = Sink(sw, KEY_C2S, PC), Sink(cw, KEY_S2C, MOBILE)
    tasks = [asyncio.create_task(pump(cr, KEY_C2S, MOBILE, "手游→服", RW.Upstream(say, shared),
                                      to_server, reply_sink=to_mobile)),
             asyncio.create_task(pump(sr, KEY_S2C, PC, "服→手游", RW.Downstream(say, shared), to_mobile))]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()
    for t in done:
        if t.exception():
            log("%s 出错：%r" % (tag, t.exception()))
    for w in (cw, sw):
        w.close()
    log("%s 断开" % tag)


async def main():
    ap = argparse.ArgumentParser(description="日服手游 ↔ PC 游戏服转换代理")
    ap.add_argument("--listen", type=int, default=22710)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--upstream", default="127.0.0.1:22700")
    a = ap.parse_args()
    h, p = a.upstream.rsplit(":", 1)
    srv = await asyncio.start_server(lambda r, w: handle(r, w, (h, int(p))), a.bind, a.listen)
    log("代理监听 %s:%d → %s" % (a.bind, a.listen, a.upstream))
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
