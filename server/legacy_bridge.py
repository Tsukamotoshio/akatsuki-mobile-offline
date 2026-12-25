"""旧实现桥：还没重写的请求交给 ../legacy（原作者 PC 版离线服务器的分叉）。

LegacyConn 继承旧的 Conn，但不开线程、不碰 socket：
  上行：手游消息 → rewrite.Upstream（手游格式 → PC 格式，手游独有请求就地代答）→ 旧的 Conn.handle
  下行：旧代码 send 出来的 PC 格式消息 → rewrite.Downstream → out（交给会话层发给手游）
旧代码的后台线程（GM 触发文件、定时器）也会调 send，所以 out 必须线程安全（会话层负责）。
每重写完一个模块，就从这里拿掉它（新路由先于桥匹配），rewrite 里对应的改写一起删。

登录由会话层做（读档、登录时间），旧实现登录后的存档回填和自愈经 after_login 照做。
"""
import logging
import os
import sys
import threading
import time

from .save import Store

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "legacy"))
import game_server as GS                                              # noqa: E402
from . import rewrite as RW                                           # noqa: E402
from .ids import C_ENERGY, C_NOTIFICATION   # noqa: E402
from .core.clock import SystemClock                                    # noqa: E402
from .services import achievement_count as AN                         # noqa: E402
from .services import notification as NT                              # noqa: E402
from .services import energy as EN                                    # noqa: E402
from .services import level as LV                                      # noqa: E402
from .services import battle_flow as BF                               # noqa: E402
from .services import dungeon as DG                                   # noqa: E402
from .services import resume as RS                                    # noqa: E402
from .services import role_instances as RI                            # noqa: E402
from .services import strength as STR                              # noqa: E402
from .services import role_sync as RSY                               # noqa: E402
from .services.airship import behaviors                              # noqa: E402
from .services.role_data import ITEM_DROP, NORMAL, sync_role_message   # noqa: E402
from .services import tutorial as TU                                  # noqa: E402

log = logging.getLogger(__name__)
# 会话状态锁（离线只有一个玩家，一把就够）：请求处理（会话层）、旧代码的定时器回调、GM 命令排队执行，
# 不然定时器改存档时新模块的工作副本会把它覆盖掉（修改丢失），或者两边同时改同一个字典改出半截状态。
STATE_LOCK = threading.RLock()


class _LockedTimer(threading.Timer):
    """旧代码约 40 处 threading.Timer（战斗结算、副本、任务的延时处理）：回调先拿 STATE_LOCK。"""

    def __init__(self, interval, function, args=None, kwargs=None):
        def run(*a, **k):
            with STATE_LOCK:
                function(*a, **k)
                if a and isinstance(a[0], LegacyConn):
                    a[0].checkpoint()                  # 延时改的状态也要进断线续玩的快照（例：败北 2.5 秒后全队回满）
        super().__init__(interval, run, args, kwargs)


class _GmTime:
    """GM 线程（GS.command_watcher）平时持锁，只在每轮 sleep 时放开。game_server 里只有这个循环调 time.sleep。"""

    def __getattr__(self, name):
        return getattr(time, name)

    def __init__(self):
        self._gm = threading.current_thread()

    def sleep(self, seconds):
        if threading.current_thread() is not self._gm:     # 以后同步上游时别处加的 sleep：不碰锁
            return time.sleep(seconds)
        STATE_LOCK.release()
        try:
            time.sleep(seconds)
        finally:
            STATE_LOCK.acquire()


def _gm_watcher():
    GS.time = _GmTime()
    with STATE_LOCK:
        GS.command_watcher()


def start(design, skip_tutorials=False):
    """旧服务器离线模式 main() 里除监听以外的事：启动时备份存档、GM 触发文件线程。
    另外把旧实现的落盘（quests.persist，离线时直接覆盖写文件）换成 Store 的原子写，返回 1 号账号的 Store（别的账号的见 accounts.py，会话登录后设 conn.store）；
    已经重写的模块，把旧实现里对应的函数换成调新实现（install_*）。"""
    import quests as Q
    import server_config as SC
    # 只支持离线模式：账号和分档由 accounts.py 做，不用旧实现的线上 / 多账号模式
    assert not (SC.ONLINE or SC.DEV_MULTI), "日服手游服务器只支持离线模式（不要设 AKATSUKI_ONLINE / AKATSUKI_DEV_MULTI）"
    store = Store(Q.SAVE_PATH, Q.SAVE_KEYS)

    def persist(conn):
        # 只认登录了的真实连接（"没有任务进度不写"在 Store.save 里）
        if getattr(conn, "store", None) is None:
            return
        try:
            conn.store.save(conn.state)
        except Exception:                            # 旧代码调 persist 时不预期异常
            log.exception("存档失败")

    Q.persist = persist
    install_energy(design)
    install_currency()
    install_achievement(design)
    install_level(design)
    install_leveling(design)
    install_backpack(design)
    install_rewards()
    install_role(design)
    install_orbment(design)
    install_quest(design)
    if skip_tutorials:
        LegacyConn.skip_quests = TU.guides(design)
    GS._gm_start_battle = lambda *args, **kwargs: log.warning("GM 的测试战没有编成，不开")          # 旧战斗开了场，客户端的战斗命令没有人接
    GS._backup_save("startup")
    threading.Timer = _LockedTimer                   # 旧代码都按 threading.Timer / 别名.Timer 取，换模块属性就都生效
    threading.Thread(target=_gm_watcher, daemon=True).start()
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
    E.get = lambda conn, t: N.get(conn.state, rules, int(t), time.time())
    # 旧商店（BC 买 AP、AP 药）按 min(当前 + 回复量, 上限) 写回，以前上限不会低于当前值；
    # 上限改按等级算以后，旧存档的 AP 可能高于上限，给旧代码的上限取两者较大的，免得回复反而变少
    E.get_cap = lambda conn: max(N.cap(conn.state, rules, N.ACTION), N.get(conn.state, rules, N.ACTION, time.time()))
    E.sync_payload = lambda conn: N.sync_payload(conn.state, rules, time.time())


def install_rewards():
    """旧实现的战斗、副本、采集、训练、登录奖励等调 legacy/rewards.py 的奖励组解析：换成新服务（services/rewards.py），
    规则按原版（每个池都抽）。数据仍用旧实现的表：调用方给的 id 都来自旧实现 PC 导出的表，见服务的说明。
    发放（grant_result）还在旧代码里，它调的货币、物品已经是新实现，角色等第 3 组。"""
    import design as D
    import rewards as RW
    from .services.rewards import Rewards
    r = Rewards({int(k): v for k, v in D.table("giftbox").items()}, {int(k): v for k, v in D.table("itemdrop").items()})
    RW.roll_itemdrop_into = lambda gid, out, depth=0: r.roll(int(gid), out, depth)
    RW.open_giftbox_into = lambda gid, out: r.open_giftbox(int(gid), out)
    RW.resolve_group = lambda gid, force=None: r.resolve(int(gid), force)
    # 旧 grant_result 发角色只改内存不落盘（货币、物品各自落盘），旧代码 12 处调用之后也不一定存：
    # 停服前没有别的落盘，角色就丢了，换角色的东西（容器、邮件、任务）却已经扣掉（2026-11-09 实机：鉴定出的 5 只みっしぃ丢了）
    import quests as Q
    grant_result = RW.grant_result

    def grant_and_save(conn, res, tag=""):
        grant_result(conn, res, tag)
        Q.persist(conn)

    RW.grant_result = grant_and_save
    # 旧实现的训练关"一次性补发"（training.backfill_stage_drops，补它自己早期漏发的礼盒差额）每次登录都跑，
    # 但通关结算不记"已补"，之后新通关的每一关登录时都会再发一次（审查实测 626 关里 259 关会重复）。
    # 我们的存档不需要这份历史补发，关掉；训练模块迁移时整个删掉。
    import training as T
    T.backfill_stage_drops = lambda conn: 0


def install_level(design):
    """等级同步 512 统一由 services/level 拼：旧代码升级、发角色后推的也走它。"""
    import handlers as H

    def h_level(conn, u32=(), u64=(), s32=(), strs=()):
        for index, body, texts in LV.messages(design, conn.state):
            conn.push(index, uint32=body, strings=texts)

    H.h_level, H.push_level_sync = h_level, h_level


def install_backpack(design):
    """旧实现到处调 legacy/items.py 的 grant / take / count / remove / take_slot：换成新实现（modules/backpack.py）。
    items.py 里没换的函数（卖却、移动、拆叠层、石英强化等）也按模块名调这些，所以一起走新规则。
    还留在旧代码里的：星石（每颗独立实例 + 星盘推送，第 3 组）照旧走旧 grant；装备的强化块（attr.enhancement，
    客户端显示装备回数 / 强化等级要用）按原版补（services/equipment.Wear.attrs：已有的回数不动，没有的给表里的初始回数）；
    旧代码别处（登录时整理背包、拼角色数据）也调 equip._normalize_eq_attrs 补这个块，原来一律写 −1（不限回数），一起换掉。
    离开探索地自动搬回倉庫是原作者加的，关掉。穿脱装备（33）在新模块。"""
    import equip as EQ
    import handlers as H
    import items as IT
    import quests as Q
    from .ids import C_BACKPACK
    from .modules import backpack as N
    rules, legacy_grant = N.Rules(design), IT.grant
    EQ._normalize_eq_attrs = lambda attr, tiid=0: rules.wear.attrs(int(tiid or 0), attr)

    def eq(conn):
        return N.equipped_slots(conn.state.get("orbments"))

    def send_changes(conn, changes):
        if changes:
            u32, u64, strs = N.change_rpcs(conn.state, changes, eq(conn))
            conn.push(C_BACKPACK, uint32=u32, uint64=u64, strings=strs)

    def grant(conn, item_id, amount=1, push=True, bp=None, attr=None):             # 旧调用方会按关键字传 push= / attr=
        iid, amount = int(item_id or 0), int(amount or 0)
        if iid <= 0 or amount <= 0:
            return 0
        if rules.row(iid).get("_class") == N.STAR:
            return legacy_grant(conn, iid, amount, push, bp, attr)
        changes = N.grant(conn.state, rules, iid, amount, RS.in_dungeon(conn.state.get(DG.RUN)), attr, eq(conn))
        IT._acc_loot(conn, "item", iid, amount)          # 副本战利品记账（通关报告用），落盘前记上
        Q.persist(conn)
        if push:
            send_changes(conn, changes)
        log.info("物品 +%d x%d（现有 %d）", iid, amount, N.count(conn.state, iid, eq(conn)))
        return N.count(conn.state, iid, eq(conn))

    def take(conn, item_id, amount=1):
        ok, changes = N.take(conn.state, int(item_id or 0), int(amount or 0), eq(conn))
        if ok and changes:
            Q.persist(conn)
            send_changes(conn, changes)
        return ok and bool(changes)

    def remove(conn, item_id, amount=None, push=True):
        iid = int(item_id or 0)
        n = min(N.count(conn.state, iid, eq(conn)), N.count(conn.state, iid, eq(conn)) if amount is None else int(amount))
        if n <= 0:
            return 0
        _, changes = N.take(conn.state, iid, n, eq(conn))
        Q.persist(conn)
        if push:
            send_changes(conn, changes)
        return n

    def take_slot(conn, slot, n=1):
        ok, changes = N.take_slot(conn.state, int(slot), int(n), eq(conn))
        if ok:
            Q.persist(conn)
            send_changes(conn, changes)
        return ok

    legacy_migrate = IT.migrate_bags

    def migrate_bags(conn):
        """登录时的整理会把リュック里的东西并进、挪进倉庫，又不告诉客户端；先拿出来，整理完放回去。没做过一次性迁移的老档照旧。"""
        items = conn.state.get("items") or {}
        packed = {k: r for k, r in items.items() if r and r.get("bp") == N.DUNGEON and IT.item_class(N.key_iid(k)) not in IT.QUARTZ_CLASSES} if conn.state.get("bag_v2_migrated") else {}
        for key in packed:
            del items[key]
        changed = legacy_migrate(conn)
        for key, rec in packed.items():
            items["%d@%d" % (N.key_iid(key), rec["slot"]) if key in items else key] = rec
        return changed

    IT.grant, IT.take, IT.remove, IT.take_slot, IT.migrate_bags = grant, take, remove, take_slot, migrate_bags
    IT.count = lambda conn, item_id: N.count(conn.state, int(item_id), eq(conn))
    IT.bag_for_item = lambda item_id: rules.page(int(item_id))
    IT.push_types = lambda conn, iid, rec: N.push_types(rec, eq(conn))
    IT.sync_json = lambda conn: N.sync_json(conn.state, eq(conn))
    IT.move_rucksack_to_storage = lambda conn, push=True: 0
    H.backpack_info_json = lambda conn: N.info_json(conn.state, equipped=eq(conn))


def install_leveling(design):
    """分队等级：加经验用新实现（services/level.gain）；更新消息用手游的格式；GM 直接设等级时 AP 上限随等级变，推一条 AP 更新让 HUD 刷新（不回满）。"""
    import leveling as L
    rules, set_level = EN.Rules(design), L.set_level

    def wrapped(conn, lv, xp=0):
        lv = set_level(conn, lv, xp)
        EN.get(conn.state, rules, EN.ACTION, time.time())
        conn.push(C_ENERGY, uint32=[[EN.UPDATE], []], strings=[[EN._json(conn.state, rules, EN.ACTION, time.time())]])
        return lv

    def push_update(conn):
        index, u32, strs = LV.player_update(conn.state)
        conn.push(index, uint32=u32, strings=strs)

    L.set_level = wrapped
    L.add_xp = lambda conn, exp: conn.gain_exp(int(exp or 0))
    L.push_update = push_update


def install_currency():
    """旧实现的商店、扭蛋、训练、副本等还在调 legacy/currency.py：换成新实现（services/currency.py）。
    旧 grant 顺带做的副本战利品记账属于旧实现的其他模块，留在这里照做。"""
    import currency as C
    import items
    import quests as Q
    from .ids import C_CURRENCY
    from .services import currency as N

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
            try:                                     # 出错也不影响发货币
                items._acc_loot(conn, "currency", t, amount)   # 副本战利品：要在落盘前记上（和旧实现顺序一致）
            except Exception:
                log.exception("副本战利品记账失败")
        return apply(conn, result)

    costs = lambda cs: [(int(t), int(a)) for t, a in cs]
    C.get = lambda conn, t: N.get(conn.state, int(t))
    C.paid = lambda conn, t: N.paid(conn.state, int(t))
    C.payload = lambda conn: N.sync_payload(conn.state)
    C.can_pay = lambda conn, cs: N.can_pay(conn.state, costs(cs))
    C.spend = lambda conn, cs: apply(conn, N.spend(conn.state, costs(cs)))
    C.grant = grant
    C.set_value = lambda conn, t, v: apply(conn, N.set_value(conn.state, int(t), int(v)))


def install_achievement(design):
    """成就的计数和达成在 services/achievement_count，进度在客户端轮询时算：旧代码里剩下的调用，评价星直接达成，其余的同步、自愈、计数都不要了
    （各处自己记）。"""
    import achv as A

    def nothing(*args, **kwargs):
        pass

    for name in vars(A).copy():
        if name.startswith(("on_", "sync_", "heal_")) or name in ("bump", "ensure_reward_notifications"):
            setattr(A, name, nothing)
    A.grant = lambda conn, ids, silent=False: conn.achieve(ids, silent)
    A._team_power = lambda conn: STR.total(conn.design, conn.state)


def install_quest(design):
    """旧实现里改任务、执行触发器的地方（训练关、无限之塔、战斗收尾）换成交给剧情引擎（services/story）。"""
    import design as D
    import handlers as H
    import quests as Q

    def complete(conn, qid, run_reward=True):
        if Q.done(conn, qid):
            return False
        conn.story("force_finish", int(qid), bool(run_reward))
        return Q.done(conn, qid)

    def start(conn, qid):
        if Q.started(conn, qid) or Q.done(conn, qid):
            return False
        conn.story("force_accept", int(qid))
        return True

    def fire(conn, tid, *args, **kwargs):
        return conn.story("server_trigger", int(tid))

    Q.start, Q.complete = start, complete
    Q.daily_quests_rollover = lambda conn: 0          # 换日由 modules/quest 管
    Q.exam_flags_apply = Q.tutorial_chain_heal = Q._heal_9016 = Q._heal_9017 = lambda conn, push=True: False          # 教学由 services/tutorial 管
    Q.set_step = lambda conn, qid, n: conn.story("force_step", int(qid), int(n))
    D.exec_trigger = D.fire_trigger = D.fire_scene = fire
    H.send_exploration_sync = lambda conn, quests=None: conn._exploration_sync()




def install_orbment(design):
    """导力器由新模块管（modules/orbment.py）。旧代码里拼导力器同步的函数（角色有增减后补发用）换成新的拼法。"""
    import handlers as H
    from .services.orbment import Orbments
    H._orbment_payload = lambda conn: Orbments(design).payload(conn.state)[0]


def install_role(design):
    """角色由新服务管（services/role_sync、role_instances）：
    - 同步：旧代码发角色、觉醒之后会自己重推一遍（handlers.push_role_sync，二十多处调用），换成用同一个函数拼、直接发出去；
    - 单个角色的刷新 561（push_role_update / push_role_update_uid / push_role_got）也由新模块拼；
    - 角色实例的增减（player_data 的 grant_role / add_role_dupe / consume_role_instance）和栏位满的提示换成新实现。
      发新角色时的等级同步还在这里调旧代码。
    旧代码按模块名调这些函数，换掉模块属性就全换了。GM 工具的批量发角色（grant_roles_bulk）不动。"""
    LegacyConn.design = design
    import airship
    import handlers as H
    import player_data as PD
    import quests as Q
    from .ids import C_BACKPACK
    from .net.frame import MSG_RPC
    from .net.rpc import Rpc, encode_rpcs

    def send(conn, msgs):
        conn.out([(MSG_RPC, encode_rpcs([Rpc.make(index, u32=u32, strs=strs)])) for index, u32, strs in msgs])

    def push(conn):
        bag = RSY.fit(design, conn.state)
        if bag:
            conn.out([(MSG_RPC, encode_rpcs([Rpc.make(C_BACKPACK, **bag)]))])
            Q.persist(conn)
        send(conn, RSY.messages(design, conn.state, bool(bag)))

    def push_update(conn, uids, source=NORMAL):
        msg = sync_role_message(design, conn.state, uids, behaviors(conn.state), source)
        if msg:
            send(conn, [msg])
        return msg is not None

    def notify_full(conn):
        send(conn, [RI.full_message()])

    def grant_role(conn, role_id, join_team=False, push_level=True):
        rid = int(role_id)
        result = RI.grant(conn.state, rid, story=join_team)
        if result == RI.FULL:
            log.warning("角色栏已满（%d），不发角色 %d", RI.capacity(conn.state), rid)
            PD.notify_role_full(conn)
        if result != RI.NEW:
            return False
        if push_level:                               # 新角色要有等级实体，否则点训练面板客户端抛 LevelException
            try:
                H.push_level_sync(conn)
            except Exception:
                log.exception("发角色后推等级同步失败")
        return True

    H.push_role_sync = push
    H.push_role_update = lambda conn, rids: push_update(conn, [PD.base_uid_of(conn, int(r)) for r in rids])
    H.push_role_update_uid = lambda conn, uid: push_update(conn, [str(uid)])
    H.push_role_got = lambda conn, rids: push_update(conn, [PD.base_uid_of(conn, int(r)) for r in rids], ITEM_DROP)
    PD.grant_role = grant_role
    PD.add_role_dupe = lambda conn, rid, count=1, uid=None: RI.add_dupes(conn.state, int(rid), count, uid)
    PD.consume_role_instance = lambda conn, rid, uid: RI.consume(conn.state, int(rid), str(uid or ""))
    PD.notify_role_full = notify_full
    PD.role_capacity = lambda conn: RI.capacity(conn.state)
    airship.OLD_SAVE_RANK = 0                        # 新旧代码谁先建飞行船数据都一样


def add_save_keys(store, keys):
    """新模块的存档键：旧实现 restore 按 SAVE_KEYS 装回，Store 按自己的键写出，两边都要加。"""
    import quests as Q
    store.add_keys(keys)
    Q.SAVE_KEYS = tuple(store.keys)


class LegacyConn(GS.Conn):
    design = None                                    # install_role 设（新模块拼同步数据要用）
    store = None                                     # 登录的账号的 Store（会话层设）
    teller = None                                    # 会话层设的 fn(ask, *args)：剧情引擎做一件事
    skip_quests = frozenset()                        # 不做的教学任务，接到就完成（配置 skip_tutorials）
    timer = None                                     # 会话层设的 fn(秒, fn, key)，见 core/context 的 after
    runner = None                                    # 会话层设的 fn(处理)：在自己的事务里跑 处理(ctx)
    checkpoint = None                                # 会话层设的 fn()：存断线续玩的状态

    def __init__(self, addr, out):
        super().__init__(None, addr)                 # 只设属性、登记到 ACTIVE_CONNS（GM 触发要用），不 start
        say = lambda text: log.info("%s:%d %s", addr[0], addr[1], text)
        self._shared = RW.Shared()
        self._up = RW.Upstream(say, self._shared)
        self._down = RW.Downstream(say, self._shared)
        self.out = out                               # 直接发给手游（不经 rewrite 改写）；任何线程都可以调
        self.lock = STATE_LOCK                       # 会话层处理每个上行消息时持有

    def providers(self):
        """新模块还要向旧实现要的东西（Ctx.legacy）。每迁走一块就删掉对应的一项。"""
        return {
            "skip_quests": lambda: self.skip_quests,
        }

    def push(self, index, uint32=None, uint64=None, sint32=None, strings=None):
        if self.state.get(BF.QUIT):
            return
        super().push(index, uint32=uint32, uint64=uint64, sint32=sint32, strings=strings)

    def story(self, ask, *args):
        """剧情引擎做一件事。"""
        return self.teller(ask, *args)

    def count(self, what):
        """{事件: 次数} 记进成就（services/achievement_count），出错只记日志。达成在客户端轮询时结算。"""
        try:
            AN.count(self.state, SystemClock().now(), what)
        except Exception:
            log.exception("成就计数失败：%s", what)

    def achieve(self, ids, silent=False):
        """直接达成这些成就（关卡和塔的评价星）。返回新达成的。"""
        import quests as Q
        added, changes = AN.grant(self.design, self.state, SystemClock().now(), ids, silent)
        if changes and self.state.get(NT.SYNCED):
            self.push(C_NOTIFICATION, uint32=[[NT.UPDATE], [0]], uint64=[[0]], strings=[[NT.update_json(changes)]])
        if added:
            Q.persist(self)
        return added

    def gain_exp(self, exp):
        """加分队经验，升级了推 AP；等级的更新由调用方推（无限之塔要等结算点完）。返回升了几级。"""
        before = int(self.state.get("player_lv") or 1)
        if exp > 0:
            for update in LV.gain(self.design, self.state, exp, time.time()):
                self.push(C_ENERGY, uint32=[[EN.UPDATE], []], strings=[[update]])
        return int(self.state.get("player_lv") or 1) - before

    def mira_spent(self, amount):
        import quests as Q
        self.count({"mira_spent": amount})
        Q.persist(self)

    def send(self, msg_type, body):
        with self._send_lock:                        # 旧代码的定时器线程也会推消息；Downstream 有状态（竞技场的围栏）
            self.out(self._down.feed(msg_type, body))

    def feed(self, mtype, body):
        forward = self._up.feed(mtype, body)
        replies, self._shared.replies = self._shared.replies, []
        self.out(replies)                            # 代答先发（和原来的代理一致），再交给旧实现
        for m, b in forward:
            self.handle(m, b)

    def after_login(self):
        """旧实现登录后对存档做的回填和自愈（属于还没重写的模块，随各模块迁走）。
        和旧 _after_login 一样逐项做，一项出错不影响别的。不做的：线上模式的几项（回收开局货币等），
        以及原作者自创的玩法（只做原版机制，2026-11-04 用户定）：开服新人礼包邮件（giftbox 990001，手游表里没有）、
        装备套装标签（随机词条体系）、男女主默认石英实物化。"""
        import battlestats as BS
        import player_data as PD
        import training as T
        self.logged_in = True
        for fix in (T.backfill_stars, BS.backfill, BS.migrate_book_ids, PD.heal_stale_role_state, PD.heal_role_ownership):
            try:
                fix(self)
            except Exception:
                log.exception("登录后存档自愈失败：%s", fix.__qualname__)

    def close(self):
        with GS.ACTIVE_LOCK:
            if self in GS.ACTIVE_CONNS:
                GS.ACTIVE_CONNS.remove(self)
