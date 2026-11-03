"""旧实现桥：还没重写的请求（包括登录）交给 ../legacy（原作者 PC 版离线服务器的分叉）。

LegacyConn 继承旧的 Conn，但不开线程、不碰 socket：
  上行：手游消息 → rewrite.Upstream（手游格式 → PC 格式，手游独有请求就地代答）→ 旧的 Conn.handle
  下行：旧代码 send 出来的 PC 格式消息 → rewrite.Downstream → out（交给会话层发给手游）
旧代码的后台线程（GM 触发文件、定时器）也会调 send，所以 out 必须线程安全（会话层负责）。
每重写完一个模块，就从这里拿掉它（新路由先于桥匹配），rewrite 里对应的改写一起删。

录制（K5 回放对照用）：设环境变量 JPM_RECORD=<目录>，每条连接写一个 JSONL，每个请求一行
  {"t": 时间, "in": 手游发来的, "out": [发回手游的], "state": {变了的会话状态键: [之前, 之后]}}
旧代码定时器推的消息单独一行 {"t", "push"}。登录那行的状态变化包含恢复出来的全部存档键，回放从它开始累加就能还原完整状态。两边都是手游格式；登录只记用户名。
"""
import copy
import json
import logging
import os
import sys
import threading
import time

from .net.frame import MSG_LOGIN, MSG_RPC
from .net.rpc import decode_client
from .save import Store

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "legacy"))
import game_server as GS                                              # noqa: E402
from . import rewrite as RW                                           # noqa: E402

log = logging.getLogger(__name__)
RECORD_DIR = os.environ.get("JPM_RECORD")


def start(design):
    """旧服务器离线模式 main() 里除监听以外的事：启动时备份存档、GM 触发文件线程。
    另外把旧实现的落盘（quests.persist，离线时直接覆盖写文件）换成 Store 的原子写，返回这个 Store；
    已经重写的模块，把旧实现里对应的函数换成调新实现（install_*）。"""
    import quests as Q
    import resume_state
    import server_config as SC
    # 只支持离线模式：线上 / 多账号模式按账号分档，这里的 Store 只有一个全局存档
    assert not (SC.ONLINE or SC.DEV_MULTI), "日服手游服务器只支持离线模式（不要设 AKATSUKI_ONLINE / AKATSUKI_DEV_MULTI）"
    store = Store(Q.SAVE_PATH, Q.SAVE_KEYS)

    def persist(conn):
        # 和旧 persist 的离线分支一样：只认真实连接（"没有任务进度不写"在 Store.save 里）
        if not hasattr(conn, "addr"):
            return
        try:
            resume_state.snapshot(conn)              # 断线续玩的恢复点；失败也照样存档（和旧实现一致）
        except Exception:
            log.exception("断线续玩快照失败")
        try:
            store.save(conn.state)
        except Exception:                            # 旧代码调 persist 时不预期异常
            log.exception("存档失败")

    Q.persist = persist
    install_energy(design)
    install_currency()
    install_notification()
    install_monster_book(design)
    GS._backup_save("startup")
    threading.Thread(target=GS.command_watcher, daemon=True).start()
    return store


def install_energy(design):
    """旧实现的训练、副本、成就等还在调 legacy/energy.py：把那些函数换成新实现（modules/energy.py），
    规则只有一份。改了值就落盘并推 513 更新（和旧实现一样）。"""
    import energy as E
    import quests as Q
    from .ids import C_ENERGY
    from .modules import energy as N
    rules = N.Rules(design)

    def apply(conn, result):
        value, updates = result
        if updates:
            Q.persist(conn)
            for j in updates:
                conn.push(C_ENERGY, uint32=[[N.UPDATE], []], strings=[[j]])
        return value

    # 旧调用方传的数可能是 None / 字符串，照旧实现转成 int
    E.spend = lambda conn, t, n: apply(conn, N.spend(conn.state, rules, int(t), int(n or 0), time.time()))
    E.grant = lambda conn, t, n: apply(conn, N.grant(conn.state, rules, int(t), int(n or 0), time.time()))
    E.set_energy = lambda conn, t, v: apply(conn, N.set_energy(conn.state, rules, int(t), int(v), time.time()))
    E.fill_all = lambda conn, v=None: apply(conn, N.fill_all(conn.state, rules, v, time.time()))
    E.raise_cap_and_fill = lambda conn, d: apply(conn, N.raise_cap_and_fill(conn.state, rules, int(d or 0), time.time()))
    E.get = lambda conn, t: N.get(conn.state, rules, int(t), time.time())
    E.get_cap = lambda conn: N.cap(conn.state, rules, N.ACTION)
    E.sync_payload = lambda conn: N.sync_payload(conn.state, rules, time.time())


def install_currency():
    """旧实现的商店、扭蛋、训练、副本等还在调 legacy/currency.py：换成新实现（modules/currency.py）。
    旧 grant 顺带做的两件事（副本战利品记账、米拉的每日成就计数）属于旧实现的其他模块，留在这里照做。"""
    import achv
    import currency as C
    import items
    import quests as Q
    from .ids import C_CURRENCY
    from .modules import currency as N

    def apply(conn, result):
        value, updates = result
        if updates:
            Q.persist(conn)
            for j in updates:
                conn.push(C_CURRENCY, uint32=[[N.UPDATE]], sint32=[[]], strings=[[j]])
            log.info("货币变动：%s", "；".join(updates))
        return value

    def grant(conn, t, amount):
        t, amount = int(t), int(amount)
        result = N.grant(conn.state, t, amount)
        if amount > 0:
            try:                                     # 旧实现里这两件出错也不影响发货币
                items._acc_loot(conn, "currency", t, amount)   # 副本战利品：要在落盘前记上（和旧实现顺序一致）
            except Exception:
                log.exception("副本战利品记账失败")
        value = apply(conn, result)
        if amount > 0 and t == N.MIRA:
            try:
                achv.on_daily(conn, "d_mira", amount)
            except Exception:
                log.exception("米拉每日成就计数失败")
        return value

    costs = lambda cs: [(int(t), int(a)) for t, a in cs]
    C.get = lambda conn, t: N.get(conn.state, int(t))
    C.paid = lambda conn, t: N.paid(conn.state, int(t))
    C.payload = lambda conn: N.sync_payload(conn.state)
    C.can_pay = lambda conn, cs: N.can_pay(conn.state, costs(cs))
    C.spend = lambda conn, cs: apply(conn, N.spend(conn.state, costs(cs)))
    C.grant = grant
    C.set_value = lambda conn, t, v: apply(conn, N.set_value(conn.state, int(t), int(v)))


def install_notification():
    """旧实现的成就模块还在调 legacy/notifications.py（发奖时加"报酬可领取"通知、领奖后移除）：换成新实现。
    手游没有 Poll，所以变更直接推 Update(18)；push=False 时只记录不推（和旧实现一样）。"""
    import notifications as NF
    import quests as Q
    from .ids import C_NOTIFICATION
    from .modules import notification as N

    def store(conn):
        return conn.state.setdefault("notifications", {})

    def apply(conn, changes, push=True):
        if changes:
            Q.persist(conn)
            if push and conn.state.get(N.SYNCED):          # 客户端同步通知之前只记录，同步时会带上完整列表
                conn.push(C_NOTIFICATION, uint32=[[N.UPDATE], [0]], uint64=[[0]], strings=[[N.update_json(changes)]])
        return bool(changes)

    NF.has = lambda conn, nid: str(int(nid)) in store(conn)
    NF.add = lambda conn, nid, push=True: apply(conn, N.add(store(conn), int(nid), int(time.time())), push)
    NF.remove = lambda conn, nid, push=True: apply(conn, N.remove(store(conn), int(nid)), push)


def install_monster_book(design):
    """旧实现的战斗、副本、竞技场还在调 legacy/battlestats.py（开战、胜利、アナライズ、各项计数）：换成新实现。
    和旧实现一样不在这里落盘（战斗流程自己会存）。登录时的旧档迁移（backfill、migrate_book_ids）随登录模块走。"""
    import battlestats as BS
    from .ids import C_MONSTER_BOOK
    from .modules import monster_book as N
    known = N.entries(design)

    def push(conn, pushes):
        for u32, strs in pushes:
            conn.push(C_MONSTER_BOOK, uint32=u32, strings=strs)

    def roles(conn):
        return [int(r) for r in (conn.state.get("battle_mobs") or {}).get("roles") or []]

    def watch_role(conn, rid, push_=True):
        rid = int(rid or 0)
        if rid > 0:
            pushes = N.watch(BS.book(conn), rid)
            if push_:
                push(conn, pushes)
        return rid

    BS.bump = lambda conn, key, n=1: push(conn, N.count(BS.stats(conn), {key: int(n)}))
    BS.sbreak = lambda conn: push(conn, N.count(BS.stats(conn), {"sbreak": 1}))
    BS.dungeon_clear = lambda conn: push(conn, N.count(BS.stats(conn), {"dungeon": 1}))
    BS.battle_start = lambda conn: push(conn, N.count(BS.stats(conn), {"total": 1, "common": 1})
                                        + N.meet(BS.book(conn), known, roles(conn)))
    BS.battle_win = lambda conn: push(conn, N.count(BS.stats(conn), {"victory": 1})
                                      + N.win(BS.book(conn), known, roles(conn)))
    BS.watch_role = watch_role
    BS.record_payload = lambda conn: N.record(BS.stats(conn))


def add_save_keys(store, keys):
    """新模块的存档键：旧实现 restore 按 SAVE_KEYS 装回，Store 按自己的键写出，两边都要加。"""
    import quests as Q
    store.add_keys(keys)
    Q.SAVE_KEYS = tuple(store.keys)


def describe(mtype, body, upstream=True):
    if mtype == MSG_RPC:
        return [{"index": r.index, "u32": r.u32, "u64": r.u64, "s32": r.s32, "strs": r.strs}
                for r in decode_client(body).rpcs]
    if mtype == MSG_LOGIN and upstream:                # 上行的登录请求只记用户名（不记密码）
        m = decode_client(body)
        return {"login": m.login.username if m.login else None}
    return {"type": mtype, "hex": body.hex()}


def jsonable(v):
    """JSON 的键只能是字符串：旧存档里有元组作键的字典（开战时的 passive_fx）。"""
    if isinstance(v, dict):
        return {k if isinstance(k, str) else repr(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


class LegacyConn(GS.Conn):
    def __init__(self, addr, out):
        super().__init__(None, addr)                 # 只设属性、登记到 ACTIVE_CONNS（GM 触发要用），不 start
        say = lambda text: log.info("%s:%d %s", addr[0], addr[1], text)
        self._shared = RW.Shared()
        self._up = RW.Upstream(say, self._shared)
        self._down = RW.Downstream(say, self._shared)
        self._out = out
        self._sent = None                            # 录制时收集本次请求发出的消息
        self._rec = None
        if RECORD_DIR:
            os.makedirs(RECORD_DIR, exist_ok=True)
            name = "%s_%d.jsonl" % (time.strftime("%Y%m%d_%H%M%S"), addr[1])
            self._rec = open(os.path.join(RECORD_DIR, name), "a", encoding="utf-8")

    def _emit(self, msgs):
        if self._sent is not None:
            self._sent += msgs
        elif self._rec and msgs:
            self._record(lambda: {"t": time.time(), "push": [describe(*m, upstream=False) for m in msgs]})
        self._out(msgs)

    def _record(self, entry):
        """录制只是辅助：出错（比如别的线程正在改会话状态）记日志、跳过这一条，不影响连接。"""
        try:
            rec = self._rec
            if rec:
                rec.write(json.dumps(jsonable(entry()), ensure_ascii=False, default=repr) + "\n")
                rec.flush()
        except Exception:
            log.exception("录制失败，跳过这一条")

    def send(self, msg_type, body):
        with self._send_lock:                        # 旧代码的定时器线程也会推消息；Downstream 有状态（角色同步分片等）
            self._emit(self._down.feed(msg_type, body))

    def feed(self, mtype, body):
        if not self._rec:
            return self._feed(mtype, body)
        try:
            t, before = time.time(), copy.deepcopy(self.state)
        except Exception:                            # 别的线程正在改状态：这一条不录
            log.exception("录制失败，跳过这一条")
            return self._feed(mtype, body)
        self._sent = []                              # 处理期间定时器推的消息也会算进这一条
        try:
            self._feed(mtype, body)
        finally:
            with self._send_lock:
                sent, self._sent = self._sent, None
        self._record(lambda: {
            "t": t, "in": describe(mtype, body), "out": [describe(*m, upstream=False) for m in sent],
            "state": {k: [before.get(k), self.state.get(k)]
                      for k in before.keys() | self.state.keys() if before.get(k) != self.state.get(k)}})

    def _feed(self, mtype, body):
        forward = self._up.feed(mtype, body)
        replies, self._shared.replies = self._shared.replies, []
        self._emit(replies)                          # 代答先发（和原来的代理一致），再交给旧实现
        for m, b in forward:
            self.handle(m, b)

    def close(self):
        with GS.ACTIVE_LOCK:
            if self in GS.ACTIVE_CONNS:
                GS.ACTIVE_CONNS.remove(self)
        rec, self._rec = self._rec, None             # 断线后旧代码的定时器还会推消息，不能再写
        if rec:
            rec.close()
