"""一条客户端连接：解帧，有新路由的 RPC 走分发层，其余（包括登录）交给旧实现桥。

所有发送都排到事件循环里按顺序做（loop.call_soon_threadsafe）：旧代码的 GM 线程也会推消息，
RC4 流必须按顺序加密、写出。
"""
import asyncio
import logging

from ..core.context import Ctx
from .frame import KEY_C2S, KEY_S2C, MSG_RPC, FrameDecoder, FrameEncoder
from .rpc import decode_client, encode_rpcs

log = logging.getLogger(__name__)


class Session:
    def __init__(self, reader, writer, router, clock, store, design, make_legacy):
        self._reader, self._writer = reader, writer
        self._router, self._clock, self._store, self._design = router, clock, store, design
        self._loop = asyncio.get_running_loop()
        self._enc = FrameEncoder(KEY_S2C)
        self.addr = writer.get_extra_info("peername")[:2]
        self.legacy = make_legacy(self.addr, self.send)

    def send(self, msgs):
        """[(消息类型, 包体)]；任何线程都可以调。"""
        if msgs:
            self._loop.call_soon_threadsafe(self._write, msgs)

    def _write(self, msgs):
        if not self._writer.is_closing():
            self._writer.write(b"".join(self._enc.encode(t, b) for t, b in msgs))

    async def run(self):
        log.info("%s:%d 接通", *self.addr)
        dec = FrameDecoder(KEY_C2S)
        try:
            while data := await self._reader.read(65536):
                for mtype, body in dec.feed(data):
                    self.on_message(mtype, body)
                await self._writer.drain()
        except (OSError, ValueError) as e:                    # 断线、包头校验不对：这条连接到此为止
            log.info("%s:%d 断开：%r", *self.addr, e)
        finally:
            self.legacy.close()
            self._writer.close()
            log.info("%s:%d 关闭", *self.addr)

    def on_message(self, mtype, body):
        rpcs = decode_client(body).rpcs if mtype == MSG_RPC else ()
        if not any(self._router.handles(r) for r in rpcs):
            self.legacy.feed(mtype, body)                     # 登录、排队，以及还没重写的 RPC
            return
        for r in rpcs:
            if self._router.handles(r):
                out = self._router.dispatch(Ctx(self._clock, self.legacy.state, self._store, self._design), r)
                # 每条 RPC 一个帧：客户端 on_message 只执行 msg.rpc_pack[0]，同一帧里后面的 RPC 会被丢掉
                self.send([(MSG_RPC, encode_rpcs([o])) for o in out])
            else:
                self.legacy.feed(MSG_RPC, encode_rpcs([r]))
