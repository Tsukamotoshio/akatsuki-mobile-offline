from dataclasses import dataclass, field

from ..net.rpc import Rpc


@dataclass
class Ctx:
    """一次请求能用的东西。存档、配置、设计数据等 K3 再加进来。"""
    clock: object
    session: dict                                    # 这条连接的会话状态
    out: list = field(default_factory=list)         # 本次请求要发出的 RPC，处理器成功后统一发

    def send(self, index, u32=(), u64=(), s32=(), strs=()):
        self.out.append(Rpc.make(index, u32, u64, s32, strs))
