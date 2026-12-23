"""路由和错误边界。

处理器是普通函数 handler(ctx, rpc)，按（模块哈希, 命令号）注册。命令号多数在第一个 uint32 桶；
Dungeon、EndlessTower、Mall、Raid、Referee 的签名第一个参数是 int，命令号在第一个 sint32 桶。
错误边界只在这里：模块里不捕获异常。存档状态经 ctx.state 取工作副本，只有成功才提交（写回会话并落盘），
出错时排队的消息和改了一半的状态一起丢掉。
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
        self._when = {}

    def route(self, index, cmd, when=None):
        """when(会话状态)：返回假时这条请求不归这个处理器，照没有路由的走（交给旧实现）。"""
        def register(fn):
            if (index, cmd) in self._routes:
                raise ValueError("路由重复：%d/%d 已由 %s 处理" % (index, cmd, self._routes[index, cmd].__qualname__))
            self._routes[index, cmd] = fn
            self._when[index, cmd] = when
            return fn
        return register

    def routes(self):
        """已注册的 (模块哈希, 命令号)。"""
        return list(self._routes)

    def handles(self, rpc, session=None):
        key = (rpc.index, command(rpc))
        return key in self._routes and (self._when[key] is None or self._when[key](session or {}))

    def dispatch(self, ctx, rpc):
        """处理一条 RPC，返回要发出的消息。三种结局：
        成功 → 提交状态，发 ctx.out；GameError → 不提交，只发它带的错误应答；
        其他异常 → 不提交，记调用栈，什么都不发（连接不断）。"""
        fn = self._routes[rpc.index, command(rpc)]
        try:
            fn(ctx, rpc)
        except GameError as e:
            log.info("%s 失败：%s", fn.__qualname__, e)
            ctx.later.clear()
            return list(e.replies)
        except Exception:
            log.exception("%s 出错，请求：%r", fn.__qualname__, rpc)
            ctx.later.clear()
            return []
        ctx.commit()
        return ctx.out
