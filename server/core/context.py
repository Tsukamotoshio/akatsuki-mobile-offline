import copy
import logging
from dataclasses import dataclass, field

from ..net.rpc import Rpc

log = logging.getLogger(__name__)


@dataclass
class Ctx:
    """一次请求能用的东西。

    存档状态经 state(键) 取：拿到的是工作副本，处理器成功后分发层才写回会话并落盘（commit），
    失败就丢弃，所以出错不会留下改了一半的状态。
    """
    clock: object
    session: dict                                    # 这条连接的会话状态（和旧实现共用 conn.state，旧存档在里面）
    store: object = None                             # save.Store；测试里可以不给
    out: list = field(default_factory=list)         # 本次请求要发出的 RPC，处理器成功后统一发
    _work: dict = field(default_factory=dict)

    def send(self, index, u32=(), u64=(), s32=(), strs=()):
        self.out.append(Rpc.make(index, u32, u64, s32, strs))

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
        if not changed:
            return
        self.session.update(changed)
        if self.store:
            try:
                self.store.save(self.session)
            except Exception:
                log.exception("存档失败")
