"""路由和错误边界。

处理器是普通函数 handler(ctx, rpc)，按（模块哈希, 命令号）注册。命令号多数在第一个 uint32 桶；
Dungeon、EndlessTower、Mall、Raid、Referee 的签名第一个参数是 int，命令号在第一个 sint32 桶。
错误边界只在这里：模块里不捕获异常。出错时只丢掉排队的消息，不回滚会话状态（存档事务是 K3a 的事），
所以处理器先校验、再改状态。
"""
import logging

from .errors import GameError

log = logging.getLogger(__name__)


def command(rpc):
    for buckets in (rpc.u32, rpc.s32):
        if buckets and buckets[0]:
            return buckets[0][0]
    return None


class Router:
    def __init__(self):
        self._routes = {}

    def route(self, index, cmd):
        def register(fn):
            if (index, cmd) in self._routes:
                raise ValueError("路由重复：%d/%d 已由 %s 处理" % (index, cmd, self._routes[index, cmd].__qualname__))
            self._routes[index, cmd] = fn
            return fn
        return register

    def handles(self, rpc):
        return (rpc.index, command(rpc)) in self._routes

    def dispatch(self, ctx, rpc):
        """处理一条 RPC，返回要发出的消息。三种结局：
        成功 → ctx.out；GameError → 只发它带的错误应答；其他异常 → 记调用栈，什么都不发（连接不断）。"""
        fn = self._routes[rpc.index, command(rpc)]
        try:
            fn(ctx, rpc)
        except GameError as e:
            log.info("%s 失败：%s", fn.__qualname__, e)
            return list(e.replies)
        except Exception:
            log.exception("%s 出错，请求：%r", fn.__qualname__, rpc)
            return []
        return ctx.out
