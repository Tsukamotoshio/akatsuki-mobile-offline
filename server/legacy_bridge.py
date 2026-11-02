"""旧实现桥：还没重写的请求（包括登录）交给 ../legacy（原作者 PC 版离线服务器的分叉）。

LegacyConn 继承旧的 Conn，但不开线程、不碰 socket：
  上行：手游消息 → rewrite.Upstream（手游格式 → PC 格式，手游独有请求就地代答）→ 旧的 Conn.handle
  下行：旧代码 send 出来的 PC 格式消息 → rewrite.Downstream → out（交给会话层发给手游）
旧代码的后台线程（GM 触发文件）也会调 send，所以 out 必须线程安全（会话层负责）。
每重写完一个模块，就从这里拿掉它（新路由先于桥匹配），rewrite 里对应的改写一起删。
"""
import logging
import os
import sys
import threading

JPM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # tools/jp_mobile
sys.path.insert(0, os.path.join(JPM, "legacy"))
sys.path.insert(0, JPM)
import game_server as GS                                              # noqa: E402
import rewrite as RW                                                  # noqa: E402

log = logging.getLogger(__name__)


def start():
    """旧服务器离线模式 main() 里除监听以外的事：启动时备份存档、GM 触发文件线程。"""
    GS._backup_save("startup")
    threading.Thread(target=GS.command_watcher, daemon=True).start()


class LegacyConn(GS.Conn):
    def __init__(self, addr, out):
        super().__init__(None, addr)                 # 只设属性、登记到 ACTIVE_CONNS（GM 触发要用），不 start
        say = lambda text: log.info("%s:%d %s", addr[0], addr[1], text)
        self._shared = RW.Shared()
        self._up = RW.Upstream(say, self._shared)
        self._down = RW.Downstream(say, self._shared)
        self._out = out

    def send(self, msg_type, body):
        with self._send_lock:                        # 旧代码的定时器线程也会推消息；Downstream 有状态（角色同步分片等）
            self._out(self._down.feed(msg_type, body))

    def feed(self, mtype, body):
        forward = self._up.feed(mtype, body)
        replies, self._shared.replies = self._shared.replies, []
        self._out(replies)                           # 代答先发（和原来的代理一致），再交给旧实现
        for m, b in forward:
            self.handle(m, b)

    def close(self):
        with GS.ACTIVE_LOCK:
            if self in GS.ACTIVE_CONNS:
                GS.ACTIVE_CONNS.remove(self)
