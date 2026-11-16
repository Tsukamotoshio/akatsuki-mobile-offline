import copy
import logging
from dataclasses import dataclass, field

from ..net.rpc import Rpc

log = logging.getLogger(__name__)
SEGMENT = 50000


def utf8_chunks(text):
    """按 UTF-8 切成 ≤50000 字节的片，不切断多字节字符（和旧实现一致，回放能逐条对上）。空文本也给一片。"""
    data, chunks = text.encode("utf-8"), []
    while data:
        n = min(SEGMENT, len(data))
        while n < len(data) and data[n] & 0xC0 == 0x80:          # 落在多字节字符中间就往前退
            n -= 1
        chunks.append(data[:n].decode("utf-8"))
        data = data[n:]
    return chunks or [""]


class _Later:
    """提交之后才拼的消息（见 Ctx.defer）。"""
    def __init__(self, fn):
        self.fn = fn


@dataclass
class Ctx:
    """一次请求能用的东西。

    存档状态经 state(键) 取：拿到的是工作副本，处理器成功后分发层才写回会话并落盘（commit），
    失败就丢弃，所以出错不会留下改了一半的状态。
    """
    clock: object
    session: dict                                    # 这条连接的会话状态（和旧实现共用 conn.state，旧存档在里面）
    store: object = None                             # save.Store；测试里可以不给
    design: object = None                            # data.Design（设计表，只读）
    out: list = field(default_factory=list)         # 本次请求要发出的 RPC，处理器成功后统一发
    # 还没重写的部分由旧实现提供的函数（legacy_bridge.LegacyConn.providers）。它们直接改会话状态：
    # 调用前不要对它们会改的存档键取工作副本，否则提交时会把它们的修改盖掉
    legacy: dict = field(default_factory=dict)
    events: object = None                            # core.events.Events；测试里可以不给（emit 就什么都不做）
    _work: dict = field(default_factory=dict)

    def send(self, index, u32=(), u64=(), s32=(), strs=()):
        self.out.append(Rpc.make(index, u32, u64, s32, strs))

    def defer(self, fn):
        """排一段要等提交之后才拼的消息：fn() 返回 [(模块哈希, u32, strs)]（可以空）。旧实现的函数读的是会话状态，
        在这里拼就能看到这次请求提交后的样子；顺序和别的 send 一样（排在哪就发在哪）。出错只记日志，别的消息照发。
        fn 也可以拿来做提交后的善后（返回空列表）。"""
        self.out.append(_Later(fn))

    def emit(self, name, **data):
        """发事件（见 core/events.py）。订阅者在同一个事务里执行。"""
        if self.events is not None:
            self.events.emit(name, self, **data)

    def send_segment(self, index, cmd, payload):
        """客户端 DataSegment 协议：先发片数（字符串形式的整数），再按顺序发各片，客户端拼起来再解析。"""
        chunks = utf8_chunks(payload)
        self.send(index, u32=[[cmd], []], strs=[[str(len(chunks))]])
        for c in chunks:
            self.send(index, u32=[[cmd], []], strs=[[c]])

    def state(self, key, default=None):
        if key not in self._work:
            v = self.session.get(key, default)
            self._work[key] = copy.deepcopy(v)
        return self._work[key]

    def put(self, key, value):
        self._work[key] = value

    def commit(self):
        """只写回内容真的变了的键；没变就不落盘。落盘出错只记日志（应答照发，下一次落盘会补上）。"""
        changed = {k: v for k, v in self._work.items() if self.session.get(k) != v}
        if changed:
            self.session.update(changed)
            if self.store:
                try:
                    self.store.save(self.session)
                except Exception:
                    log.exception("存档失败")
        if any(isinstance(o, _Later) for o in self.out):
            self.out = [m for o in self.out for m in self._resolve(o)]

    @staticmethod
    def _resolve(item):
        if not isinstance(item, _Later):
            return [item]
        try:
            return [Rpc.make(index, u32=u32, strs=strs) for index, u32, strs in item.fn()]
        except Exception:
            log.exception("提交后的消息拼不出来")
            return []
