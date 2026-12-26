import copy
import logging
from dataclasses import dataclass, field

from ..net.rpc import Rpc

log = logging.getLogger(__name__)
UID = "uid-local-%d"                                 # 玩家 uid，按账号编号。客户端按它存战斗模式等本机设置，账号之间不能一样
ACCOUNT = "_account"                                # 会话键：账号编号（登录时填，不进存档）
SEGMENT = 50000


def uid_of(s):
    return UID % (s.get(ACCOUNT) or 1)


def utf8_chunks(text):
    """按 UTF-8 切成 ≤50000 字节的片，不切断多字节字符。空文本也给一片。"""
    data, chunks = text.encode("utf-8"), []
    while data:
        n = min(SEGMENT, len(data))
        while n < len(data) and data[n] & 0xC0 == 0x80:          # 落在多字节字符中间就往前退
            n -= 1
        chunks.append(data[:n].decode("utf-8"))
        data = data[n:]
    return chunks or [""]


class UndeclaredKey(KeyError):
    """服务读写了工作副本没声明的存档键。"""


class WorkCopy(dict):
    """工作副本：只装声明过的存档键（深拷贝）。服务读写没声明的键直接抛 UndeclaredKey——不然读到的是默认值、写的东西提交时丢掉，
    结果悄悄算错（审查反复抓到过：抽卡读不到 quests、返还漏 role_max_extra……）。read 是只读借来的键，不写回。"""

    def __init__(self, session, keys, read=()):
        super().__init__((k, copy.deepcopy(session[k])) for k in keys if k in session)
        for k in read:
            if k in session:
                super().__setitem__(k, copy.deepcopy(session[k]))   # 借来的也拷：服务原地改了也碰不到会话
        self.keys_ = tuple(keys)
        self.read_only = frozenset(read) - frozenset(keys)
        self.allowed = frozenset(keys) | frozenset(read)

    def _check(self, key):
        if key not in self.allowed:
            raise UndeclaredKey("工作副本没有声明存档键 %r（在模块的 KEYS 里加上）" % (key,))

    def __getitem__(self, key):
        self._check(key)
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        self._check(key)
        if key in self.read_only:
            raise UndeclaredKey("存档键 %r 是只读借来的，不能改（要改就声明成可写键）" % (key,))
        super().__setitem__(key, value)

    def update(self, *a, **k):
        for key, value in dict(*a, **k).items():
            self[key] = value

    def __delitem__(self, key):
        self._check(key)
        super().__delitem__(key)

    def __contains__(self, key):
        self._check(key)
        return super().__contains__(key)

    def get(self, key, default=None):
        self._check(key)
        return super().get(key, default)

    def setdefault(self, key, default=None):
        self._check(key)
        return super().setdefault(key, default)

    def pop(self, key, *default):
        self._check(key)
        return super().pop(key, *default)

    def writable(self):
        """要写回会话的 (键, 值)：声明的可写键里副本中有的。"""
        return [(k, super(WorkCopy, self).__getitem__(k)) for k in self.keys_ if super(WorkCopy, self).__contains__(k)]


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
    session: dict                                    # 这条连接的会话状态（存档读进来的也在里面）
    store: object = None                             # save.Store；测试里可以不给
    design: object = None                            # data.Design（设计表，只读）
    out: list = field(default_factory=list)         # 本次请求要发出的 RPC，处理器成功后统一发
    events: object = None                            # core.events.Events；测试里可以不给（emit 就什么都不做）
    timer: object = None                             # 会话层给的 fn(秒, fn, key)，见 after；测试里可以不给（after 就什么都不做）
    _work: dict = field(default_factory=dict)
    later: list = field(default_factory=list)       # 发完以后做的事，见 after_send

    def send(self, index, u32=(), u64=(), s32=(), strs=()):
        self.out.append(Rpc.make(index, u32, u64, s32, strs))

    def defer(self, fn):
        """排一段要等提交之后才拼的消息：fn() 返回 [(模块哈希, u32, strs)]（可以空）。在这里拼就能看到这次请求提交后的样子；顺序和别的 send 一样（排在哪就发在哪）。出错只记日志，别的消息照发。
        fn 也可以拿来做提交后的善后（返回空列表）。"""
        self.out.append(_Later(fn))

    def after_send(self, fn):
        """提交、消息都发出去以后再做 fn()。"""
        self.later.append(fn)

    def attempt(self, what, fn, *args):
        """做一件失败了也不连累这次请求的事：出错只记日志，它改的东西、排的消息都撤掉，返回 None。"""
        work, out, later = copy.deepcopy(self._work), len(self.out), len(self.later)
        try:
            return fn(*args)
        except Exception:
            log.exception("%s 出错，这一项不算", what)
            self._work = {k: self._work[k] if self._work.get(k) == v else v for k, v in work.items()}       # 没动过的还是原来那份，外面可能正拿着用
            del self.out[out:], self.later[later:]

    def after(self, seconds, fn, key=None, always=False):
        """提交之后再过几秒，另开一个事务跑 fn(ctx)。同一个 key 又排一次就从这一次重新算。那时断线了就不跑；
        always：断线了也跑（存档要跟着往下走的，不只是推消息）。"""
        if self.timer:
            self.after_send(lambda: self.timer(seconds, fn, key, always))

    def run_later(self):
        for fn in self.later:
            try:
                fn()
            except Exception:
                log.exception("发完应答之后的连带出错")

    def emit(self, name, **data):
        """发事件（见 core/events.py）。订阅者在同一个事务里执行。"""
        if self.events is not None:
            self.events.emit(name, self, **data)

    def emit_each(self, name, **data):
        """发事件，订阅者各管各的：一个出错只撤掉它自己的（见 attempt），别的照做。"""
        for fn in self.events.subscribers(name) if self.events is not None else ():
            self.attempt("%s 的 %s" % (fn.__module__, name), lambda: fn(self, **data))

    def send_segment(self, index, cmd, payload):
        """客户端 DataSegment 协议：先发片数（字符串形式的整数），再按顺序发各片，客户端拼起来再解析。"""
        chunks = utf8_chunks(payload)
        self.send(index, u32=[[cmd], []], strs=[[str(len(chunks))]])
        for c in chunks:
            self.send(index, u32=[[cmd], []], strs=[[c]])

    def state(self, key, default=None):
        if key not in self._work:
            v = self.session.get(key, default)
            if v is None:                            # 没有这个键：不留 None，后面带默认值的读取和工作副本才拿得到默认值
                return None
            self._work[key] = copy.deepcopy(v)
        return self._work[key]

    def put(self, key, value):
        self._work[key] = value

    def work(self, keys, read=()):
        """取一份工作副本（WorkCopy）：服务在上面算，成功了 put_work 写回，失败丢掉。这次请求里前面已经改了的，从改过的拷。"""
        return WorkCopy({**self.session, **self._work}, keys, read)

    def put_work(self, work):
        for key, value in work.writable():
            self.put(key, value)

    def commit(self):
        """只写回内容真的变了的键；没变就不落盘。落盘出错只记日志（应答照发，下一次落盘会补上）。"""
        before = self.session.get("items")
        if self._work.get("items", before) != before:
            self.emit_each("items_changed", before=before)
        changed = {k: v for k, v in self._work.items() if self.session.get(k) != v}
        if changed:
            self.session.update(changed)
            if self.store and any(k in self.store.keys for k in changed):          # 只在内存里的键（进行中的战斗）不用落盘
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
