"""一条客户端连接：解帧；登录在这里做（应答、读档、on_login），
RPC 走分发层。设了 JPM_RECORD 就录下每个上行消息（record.py）。

所有发送都排到事件循环里按顺序做（loop.call_soon_threadsafe）：定时器的线程也会推消息，
RC4 流必须按顺序加密、写出。
"""
import asyncio
import logging
import threading

from .. import record
from ..accounts import Refused
from ..core.context import ACCOUNT, Ctx
from ..services import battle_flow as BF
from ..services import currency as CUR
from ..services import dungeon as DG
from ..services import resume as RS
from .frame import KEY_C2S, KEY_S2C, MSG_LOGIN, MSG_RPC, FrameDecoder, FrameEncoder
from .rpc import decode_client, encode_login_reply, encode_rpcs

log = logging.getLogger(__name__)
LOCK = threading.RLock()         # 会话状态锁：请求和定时器排队执行，不然定时器改的会被请求的工作副本盖掉。单机一把就够，同一个账号换连接时也靠它
LOGIN_WRONG = 16                 # 「IDまたはパスワード」不对
LOGIN_SERVER_ERROR = 5            # LoginErrno 没有"服务器出错"，借 5（LoginLimitReached）


def login_event(ctx):
    """发 login 事件（core/events.py）：订阅者做登录时的一次性整理。"""
    ctx.emit("login")


class Session:
    def __init__(self, reader, writer, router, clock, open_save, design, on_login, events=None, on_request=None):
        self._reader, self._writer = reader, writer
        self._router, self._clock, self._store, self._design = router, clock, None, design       # 存档要登录了才知道是哪个账号的
        self._open_save = open_save                   # fn(用户名, 密码) → Store（accounts.Accounts.open_save）
        self._on_login = on_login                     # modules.login.enter：读完档以后进游戏的第一件事
        self._events = events
        self._on_request = on_request                 # modules.login.tick：每个上行消息之前（跨日检查）
        self._logged_in = self._closed = False
        self._timers = {}                             # {key: 还没到点的定时器}，见 timer
        self._loop = asyncio.get_running_loop()
        self._enc = FrameEncoder(KEY_S2C)
        self.addr = writer.get_extra_info("peername")[:2]
        self.state = {}                               # 会话状态，登录时装进存档
        self._rec = record.Recorder(self.addr) if record.DIR else None

    def send(self, msgs):
        """[(消息类型, 包体)]；任何线程都可以调。"""
        if msgs:
            if self._rec:
                self._rec.sent(msgs)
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
            self._closed = True
            if self._rec:
                self._rec.close()
            self._writer.close()
            log.info("%s:%d 关闭", *self.addr)

    def on_message(self, mtype, body):
        """同一连接的消息本来就按到达顺序一个一个处理；再持状态锁，和定时器排队。"""
        with LOCK:
            if self._rec:
                self._rec.request(mtype, body, self.state, lambda: self._handle(mtype, body))
            else:
                self._handle(mtype, body)

    def _ctx(self):
        return Ctx(self._clock, self.state, self._store, self._design, events=self._events, timer=self.timer)

    def _run(self, fn):
        """在一个事务里跑 fn(ctx)，成功就提交并发出它排的消息；出错记日志、什么都不留（和分发层的规矩一样）。
        返回成没成功。"""
        ctx = self._ctx()
        try:
            fn(ctx)
        except Exception:
            log.exception("%s 出错", getattr(fn, "__qualname__", fn))
            return False
        ctx.commit()
        self._send_rpcs(ctx.out)
        ctx.run_later()
        return True

    def timer(self, seconds, fn, key=None, always=False):
        """过几秒在自己的事务里跑 fn(ctx)（Ctx.after）。和请求排队；断线、強制終了之后不跑（always 的照跑），被顶掉的都不跑：存档归新连接了。"""
        def run():
            with LOCK:
                if key is not None:
                    if self._timers.get(key) is not timer:     # 等锁的时候又重排了
                        return
                    del self._timers[key]
                if self._store is None or not always and (self._closed or self.state.get(BF.QUIT)):
                    return
                self._run(fn)
                self.checkpoint()                              # 改的状态也要进断线续玩的快照
        if key in self._timers:
            self._timers.pop(key).cancel()
        timer = threading.Timer(seconds, run)
        timer.daemon = True
        if key is not None:
            self._timers[key] = timer
        timer.start()

    def checkpoint(self, keep=RS.after, *args):
        """每个上行消息处理之前 / 之后：存断线续玩要用的状态。出错只记日志。"""
        if not self._logged_in or self._store is None:
            return
        try:
            if keep(self.state, self._store.keys, *args):
                self._store.save(self.state)
        except Exception:
            log.exception("断线续玩的状态没存下")

    def story(self, ask, *args):
        """剧情引擎做一件事，单独一个事务（见 core/events 的 story）。返回成没成功。"""
        def story(ctx):
            ctx.emit("story", ask=ask, args=args)
        return self._run(story)

    def _refuse(self, errno):
        """登录失败。连接留着让客户端读到应答、自己关（马上断开它会显示成通信错误）。"""
        self.send([(MSG_LOGIN, encode_login_reply(False, errno))])

    def retire(self):
        """同一个账号从别的连接登录了：这条断开，不再落盘（还没到点的定时器会用旧状态存档，盖掉新连接的进度）。"""
        log.info("%s:%d 被同一账号的新登录顶掉", *self.addr)
        self._store = None
        self._writer.close()

    def login(self, who):
        """验账号，读它的存档装进会话状态，再进游戏（on_login）。
        账号文件或存档坏了回登录失败：不能当新号开始，下次落盘会冲掉它。"""
        if self._logged_in:                                  # 一条连接只登录一次：状态里装着上一个账号的东西
            self._writer.close()
            return
        try:
            store = self._open_save(who.username, who.password)
            if store.owner:
                store.owner.retire()
            saved = store.restore()
        except Refused as e:
            log.info("%s:%d 登录被拒：%s", *self.addr, e)
            return self._refuse(LOGIN_WRONG)
        except (OSError, ValueError):
            log.exception("账号文件或存档读不了，拒绝登录")
            return self._refuse(LOGIN_SERVER_ERROR)
        self._store = store
        store.owner = self
        self.send([(MSG_LOGIN, encode_login_reply(True))])
        self.state.update(saved)
        self.state[ACCOUNT] = store.number
        log.info("%s:%d 登录，已读档：%s", *self.addr, who.username)
        self.state[RS.OFFER] = RS.wanted(self.state, self.state.get(DG.RUN))
        self._store.save(self.state)               # 改过版本的存档先落盘
        self._logged_in = True
        if self._on_request:
            self._run(self._on_request)                   # 跨日检查单独一个事务：订阅者出错不连累进游戏
        self._run(login_event)                            # 登录时的一次性整理（存档自愈），同样单独一个事务，在各模块同步之前
        if not self._run(self._on_login):
            self._writer.close()                          # 进不了游戏就断线，别让客户端一直等"会话建立"

    def _send_rpcs(self, out):
        # 每条 RPC 一个帧：客户端 on_message 只执行 msg.rpc_pack[0]，同一帧里后面的 RPC 会被丢掉
        self.send([(MSG_RPC, encode_rpcs([o])) for o in out])

    def _handle(self, mtype, body):
        if mtype == MSG_LOGIN:
            who = decode_client(body).login
            return self.login(who) if who else self._refuse(LOGIN_WRONG)
        if self._on_request and self._logged_in:
            self._run(self._on_request)
        rpcs = decode_client(body).rpcs if mtype == MSG_RPC else ()
        self.checkpoint(RS.before, rpcs)
        mira = CUR.get(self.state, CUR.MIRA)
        self._requests(mtype, body, rpcs)
        spent = mira - CUR.get(self.state, CUR.MIRA)                # 花米拉的地方很多，统一在这里看这次请求少了多少
        if spent > 0:
            self._run(lambda ctx: ctx.emit("count", what={"mira_spent": spent}))
        self.checkpoint()

    def _requests(self, mtype, body, rpcs):
        if mtype != MSG_RPC:
            log.info("消息 %d（排队之类）不用处理", mtype)
        for r in rpcs:
            if self._router.handles(r):
                ctx = self._ctx()
                self._send_rpcs(self._router.dispatch(ctx, r))
                ctx.run_later()
            else:
                log.warning("没有处理的请求：%r", r)
