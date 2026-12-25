"""一条客户端连接：解帧；登录在这里做（应答、读档、旧实现的存档自愈、on_login），
有新路由的 RPC 走分发层，其余交给旧实现桥。设了 JPM_RECORD 就录下每个上行消息（record.py）。

所有发送都排到事件循环里按顺序做（loop.call_soon_threadsafe）：旧代码的 GM 线程也会推消息，
RC4 流必须按顺序加密、写出。
"""
import asyncio
import logging
import threading

from .. import record
from ..accounts import Refused
from ..core.context import Ctx
from ..services import battle_flow as BF
from ..services import currency as CUR
from ..services import dungeon as DG
from ..services import resume as RS
from .frame import KEY_C2S, KEY_S2C, MSG_LOGIN, MSG_RPC, FrameDecoder, FrameEncoder
from .rpc import decode_client, encode_login_reply, encode_rpcs

log = logging.getLogger(__name__)
LOGIN_WRONG = 16                 # 「IDまたはパスワード」不对
LOGIN_SERVER_ERROR = 5            # LoginErrno 没有"服务器出错"，旧实现服务器侧失败也回 5（LoginLimitReached）


def login_event(ctx):
    """发 login 事件（core/events.py）：订阅者做登录时的一次性整理。"""
    ctx.emit("login")


class Session:
    def __init__(self, reader, writer, router, clock, open_save, design, make_legacy, on_login, events=None, on_request=None):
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
        self.legacy = make_legacy(self.addr, self.send)
        self.legacy.runner = self._run
        self.legacy.teller = self.story
        self.legacy.timer = self.timer
        self.legacy.checkpoint = self.checkpoint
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
            self.legacy.close()
            if self._rec:
                self._rec.close()
            self._writer.close()
            log.info("%s:%d 关闭", *self.addr)

    def on_message(self, mtype, body):
        """同一连接的消息本来就按到达顺序一个一个处理；再持旧实现桥的状态锁，和旧代码的定时器、GM 命令排队。"""
        with self.legacy.lock:
            if self._rec:
                self._rec.request(mtype, body, self.legacy.state, lambda: self._handle(mtype, body))
            else:
                self._handle(mtype, body)

    def _ctx(self):
        return Ctx(self._clock, self.legacy.state, self._store, self._design, legacy=self.legacy.providers(),
                   events=self._events, timer=self.timer)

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
            with self.legacy.lock:
                if key is not None:
                    if self._timers.get(key) is not timer:     # 等锁的时候又重排了
                        return
                    del self._timers[key]
                if self._store is None or not always and (self._closed or self.legacy.state.get(BF.QUIT)):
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
            if keep(self.legacy.state, self._store.keys, *args):
                self._store.save(self.legacy.state)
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
        """同一个账号从别的连接登录了：这条断开，不再落盘（旧实现的定时器还会用旧状态调存档，会盖掉新连接的进度）。"""
        log.info("%s:%d 被同一账号的新登录顶掉", *self.addr)
        self._store = self.legacy.store = None
        self._writer.close()

    def login(self, who):
        """验账号，读它的存档装进会话状态，旧实现的存档自愈，再进游戏（on_login）。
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
        self._store = self.legacy.store = store
        store.owner = self
        self.send([(MSG_LOGIN, encode_login_reply(True))])
        self.legacy.state.update(saved)
        log.info("%s:%d 登录，已读档：%s", *self.addr, who.username)
        self.legacy.after_login()
        self.legacy.state[RS.OFFER] = RS.wanted(self.legacy.state, self.legacy.state.get(DG.RUN))
        self._store.save(self.legacy.state)               # 自愈改的东西先落盘（旧实现也是改了就存）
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
        mira = CUR.get(self.legacy.state, CUR.MIRA)
        self._requests(mtype, body, rpcs)
        spent = mira - CUR.get(self.legacy.state, CUR.MIRA)                # 花米拉的地方很多，统一在这里看这次请求少了多少
        if spent > 0:
            self.legacy.mira_spent(spent)
        self.checkpoint()

    def _requests(self, mtype, body, rpcs):
        if not any(self._router.handles(r, self.legacy.state) for r in rpcs):
            self.legacy.feed(mtype, body)                     # 排队，以及还没重写的 RPC
            return
        for r in rpcs:
            if self._router.handles(r, self.legacy.state):
                ctx = self._ctx()
                self._send_rpcs(self._router.dispatch(ctx, r))
                ctx.run_later()
            else:
                self.legacy.feed(MSG_RPC, encode_rpcs([r]))
