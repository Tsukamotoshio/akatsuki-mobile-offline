# -*- coding: utf-8 -*-
"""wa253：Conn.send 并发安全（RC4 出流 + sendall 必须在同一把锁）。

2026-10-25 实机：部署重启后 Studio 的 `roledel`/`testlineup`（大批 S_ROLE
同步）与周期推送同时到达，两个线程并发 `send()` → RC4 出流密钥流和
socket 字节流交错。客户端 output_log 从 20:59:17 起刷了 138 条
`invalid header checksum`，整条流从此错位（所有子系统收不到包）。

本测试用多线程并发送帧，再从头解密整条字节流逐帧校验：
  S1 每个帧头校验和正确（=RC4 密钥流没有错位）；
  S2 每帧 body 完整且不被别的线程内容穿插；
  S3 帧数 = 线程数 × 每线程帧数。
"""
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("AKATSUKI_NO_AT_BONUS", "1")

import game_server as GS   # noqa: E402
import titan as T          # noqa: E402


class FakeSock:
    """记录 sendall 的内容；模拟 TCP 可能的分段写入。"""

    def __init__(self):
        self.data = bytearray()

    def sendall(self, b):
        n = len(b)
        if n > 64:
            self.data += b[:n // 2]
            self.data += b[n // 2:]
        else:
            self.data += b

    def close(self):
        pass


sock = FakeSock()
conn = GS.Conn(sock, ("test", 0))

N_THREADS = 6
N_FRAMES = 40
BODY_SIZE = 800


def worker(tid):
    body = bytes([tid]) * BODY_SIZE
    for _ in range(N_FRAMES):
        conn.send(T.MSG_RPC, body)


ths = [threading.Thread(target=worker, args=(i,))
       for i in range(N_THREADS)]
for t in ths:
    t.start()
for t in ths:
    t.join()

rc4 = T.RC4(T.KEY_S2C)
raw = rc4.crypt(bytes(sock.data))
i = 0
count = 0
per = {}
while i < len(raw):
    assert len(raw) - i >= 4, ("S1 帧头被截断", i, len(raw))
    chk, mtype = raw[i], raw[i + 1]
    size = (raw[i + 2] << 8) | raw[i + 3]
    expect = (((mtype * 3 + size) % T.CHKSUM_MOD) ^ T.CHKSUM_KEY) & 0xFF
    assert chk == expect, (
        "S1 第 %d 帧校验和错（RC4 流错位）: got 0x%02x expect 0x%02x"
        % (count, chk, expect))
    body = raw[i + 4:i + 4 + size]
    assert len(body) == size, ("S2 第 %d 帧 body 不完整" % count)
    tid = body[0]
    assert body == bytes([tid]) * size, (
        "S2 第 %d 帧 body 被别的线程穿插: tid=%s size=%s"
        % (count, tid, size))
    per[tid] = per.get(tid, 0) + 1
    i += 4 + size
    count += 1

assert count == N_THREADS * N_FRAMES, ("S3 帧数", count)
assert all(v == N_FRAMES for v in per.values()), per
print("S1-S3 OK：%d 帧并发发送，头校验/帧体/计数全部正确" % count)

# S4：send() 必须把 RC4 加密和 sendall 放在同一把锁里
import inspect  # noqa: E402
src = inspect.getsource(GS.Conn.send)
assert "with self._send_lock" in src, src
assert "sendall(T.frame" in src, src
print("S4 OK：Conn.send 在 _send_lock 内完成 RC4 加密 + sendall")

print("ALL OK（wa253 sendlock）")
