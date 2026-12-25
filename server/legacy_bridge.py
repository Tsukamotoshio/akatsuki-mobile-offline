"""旧实现桥：还没重写的请求交给 ../legacy（原作者 PC 版离线服务器的分叉）。

LegacyConn 继承旧的 Conn，但不开线程、不碰 socket：
  上行：手游消息 → rewrite.Upstream（手游格式 → PC 格式，手游独有请求就地代答）→ 旧的 Conn.handle
  下行：旧代码 send 出来的 PC 格式消息 → rewrite.Downstream → out（交给会话层发给手游）
旧代码的后台线程（GM 触发文件、定时器）也会调 send，所以 out 必须线程安全（会话层负责）。
每重写完一个模块，就从这里拿掉它（新路由先于桥匹配），rewrite 里对应的改写一起删。

登录由会话层做（读档、登录时间），旧实现登录后的存档回填和自愈经 after_login 照做。
"""
import json
import logging
import os
import sys
import threading
import time

from .save import Store

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "legacy"))
import game_server as GS                                              # noqa: E402
from . import legacy_battle as FIN                                   # noqa: E402
from . import legacy_resume as LR                                     # noqa: E402
from . import rewrite as RW                                           # noqa: E402
from .core.dispatch import command                                   # noqa: E402
from .ids import C_ARENA, C_CONQUERING, C_EXPLORATION, S_EXPLORATION   # noqa: E402
from .proto import MODULES                                           # noqa: E402
from .services import level as LV                                      # noqa: E402
from .services.craft import Crafts                                    # noqa: E402
from .services import cities as CT                                    # noqa: E402
from .services import dungeon as DG                                   # noqa: E402
from .services import dungeon_battle as DB                             # noqa: E402
from .services import quest as QUEST                                  # noqa: E402
from .services import resume as RS                                    # noqa: E402
from .services.role_data import RoleData, instances, owned_roles      # noqa: E402
from .services import tutorial as TU                                  # noqa: E402
from .services.battle import start as BS                              # noqa: E402
from .services.battle.hero import Heroes                              # noqa: E402
from .services.battle import state as ST                              # noqa: E402
from .services.endless_tower import DAILY_KEY as TOWER_DAILY_KEY      # noqa: E402
from .modules import role as role_module                              # noqa: E402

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
                    a[0].after()                     # 延时改的状态也要进断线续玩的快照（例：败北 2.5 秒后全队回满）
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
    import resume_state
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
    resume_state.should_reconnect = lambda conn: conn.resuming and not RS.in_dungeon(conn.state.get(DG.RUN))   # 探索同步还在旧实现，它问这里要不要弹「戦闘を再開しますか」；地城的在登录时就问过
    install_energy(design)
    install_currency()
    install_notification()
    install_achievement(design)
    install_monster_book(design)
    install_training(design)
    install_level(design)
    install_leveling(design)
    install_gacha(design)
    install_backpack(design)
    install_rewards()
    install_identify(design)
    install_proficiency(design)
    install_transmute(design)
    install_role(design)
    install_orbment(design)
    install_dungeon_floors()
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
    E.raise_cap_and_fill = lambda conn, d: apply(conn, N.level_up(conn.state, rules, time.time()))   # 旧等级模块先写好 player_lv 再调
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


def install_proficiency(design):
    """熟練度訓練（S_BACKPACK 35 → 36）：旧 equip.handle_backpack 调 _upgrade_equipment，换成手游表的规则（services/equipment）。
    手游上行多了次数（一次升 N 级）；成本整串一起校验，够了才扣、才升（同成同败）。角色 uid → 角色 id、
    升级后推角色更新还用旧代码（角色在第 3 组）。和旧实现的差别：成本、升阶链按手游表，升阶查角色稀有度。"""
    import achv
    import currency as C
    import equip as EQ
    import handlers as H
    import items as IT
    import quests as Q
    from .services import equipment as E
    rules = E.Proficiency(design)

    def upgrade(conn, u32, u64, s32, strs):
        rid_req = u64[0][0] if u64 and u64[0] else 0
        args = list(u32[1]) if len(u32) > 1 else []
        kind = E.ARMOR if args and args[0] >= 2 else E.WEAPON          # 客户端发 EquipmentType + 1
        count = args[1] if len(args) > 1 else 1
        uid = strs[0][0] if strs and strs[0] else ""
        rid = H._rid_by_uid(conn, uid) if uid else 0
        err, curr, items, eqid, lv = rules.plan(conn.state, int(rid), kind, count) if rid else (E.FAIL, {}, {}, 0, 0)
        if err == E.OK and not C.can_pay(conn, list(curr.items())):
            err = E.NO_CURRENCY
        if err == E.OK and not all(IT.count(conn, i) >= n for i, n in items.items()):
            err = E.NO_ITEMS
        if err == E.OK and not (C.spend(conn, list(curr.items())) and all(IT.take(conn, i, n) for i, n in items.items())):
            err = E.FAIL                                  # 上面刚校验过够，不会走到这里
        if err == E.OK:
            base = [rules.current({}, int(rid), k)[0] for k in (E.WEAPON, E.ARMOR)]
            ovr = list((conn.state.get("equip_ovr") or {}).get(str(rid)) or base)
            ovr += base[len(ovr):]                        # 补齐到武器 / 防具两项
            ovr[kind] = eqid
            conn.state.setdefault("equip_ovr", {})[str(rid)] = ovr
            lvs = list((conn.state.get("equip_lv") or {}).get(str(rid)) or [0, 0])
            lvs[kind] = lv
            conn.state.setdefault("equip_lv", {})[str(rid)] = lvs
            achv.on_proficiency(conn, count)
            Q.persist(conn)
        EQ._reply(conn, EQ._REPLY_UPGRADE, rid_req, 0, err)
        if err == E.OK:
            H.push_role_update(conn, [int(rid)])
        log.info("熟練度訓練：角色 %s 类型 %d ×%d → equipment %s +%d，错误码 %d", rid, kind, count, eqid, lv, err)

    EQ._upgrade_equipment = upgrade


def install_transmute(design):
    """装備強化（S_BACKPACK 97 → 98）和装備錬成（99 → 100）：旧 equip._enhance / _recreate 换成手游表的规则
    （services/equipment 的 Enhance / Recreate，费用和客户端界面显示的一致）。
    上行 u32 [cmd] [transmuteType, 装备种类(, keepAttr)] + strs [角色 uid, 目标 uid, 素材 uid…]（角色 uid 没穿着时是空串，占位不能滤掉）。
    目标在背包或穿在角色身上（旧 _find_target 定位）；素材必须在背包里、各不相同、不是目标、不是装在导力器上的石英。
    先全部校验，再在同一份存档里扣货币、扣费用物品、扣素材、改目标，落盘一次，然后推送、回包。
    石英（transmuteType 1）先不放行（和旧实现一样回失败）：装着的石英要推导力器 / 角色更新，2f 导力器时再接、再实机验。
    旧代码按 PC 表查等级组和每级上限（_level_group / _lv_limits），任务同步时还会用它把存档里的强化等级"规范化"
    （items.migrate_bags → _normalize_level_pair），PC 和手游的上限不同，强化后的等级会被改掉：两个都换成手游表。
    錬成和旧实现的差别：素材按强化组凑齐才行（旧实现不查）；产出只按 _syntheticBox 抽（旧实现抽不到时从高一星、
    再不行同星的装备池里随便给）；保留属性只带 eq_extra_attr（原版的装備ステータスボーナス），旧实现还带原作者自创的
    特殊词条 eq_traits、补套装 eq_set_id，自创机制不迁移，有意丢弃；
    穿着的装备錬成后产出还穿在原角色身上（客户端提示"残り装備回数 −1"，原版不脱下；旧实现脱下放进背包）；
    原作者自创的「改造」（keepAttr ≥ 20 重滚单条词条 / 套装）不迁移，回失败。
    装備回数按原版（services/equipment.Wear）：产出给初始回数，穿着的錬成后 = 初始回数 − 1。"""
    import copy

    import achv
    import equip as EQ
    import quests as Q
    from .ids import C_BACKPACK, C_CURRENCY
    from .modules import backpack as N
    from .services import beginner_carnival as BC
    from .services import currency as CN
    from .services import equipment as E
    from .services.rewards import Rewards
    rules, wear = E.Enhance(design), E.Wear(design)
    remake = E.Recreate(design, Rewards(design.table("giftbox"), design.table("itemdrop")))
    bag_rules = N.Rules(design)
    max_mats = 5                                    # 客户端素材格 5 个

    def level_group(iid):
        iid = int(iid or 0)
        return rules.row(iid)["_levelGroup"] if rules.can_enhance(iid) else 0

    def lv_limits(iid):
        """旧格式 (lvMax, {"lv": 上限})；不能强化的物品给空表，旧的规范化就原样返回。"""
        if not rules.can_enhance(int(iid or 0)):
            return 0, {}
        _, _, hi, caps, _ = rules.levels(int(iid))
        return hi, {str(k): v for k, v in caps.items()}

    EQ._level_group, EQ._lv_limits = level_group, lv_limits

    def level_of(rec):
        lv = ((rec.get("attr") or {}).get("enhancement") or {}).get("level") or {}
        return int(lv.get("lv") or 0), int(lv.get("xp") or 0)

    def equipped(conn):
        return N.equipped_slots(conn.state.get("orbments"))

    def inputs(conn, args, uids):
        """定位目标和素材。返回 (目标 (iid, 记录, mode, 槽, owner), 素材 [(槽, 物品 id, 强化等级)])，不合法返回 (None, [])。"""
        if len(uids) < 3 or not args or args[0] != 0:
            return None, []
        target = EQ._find_target(conn, uids[1], str(uids[0] or ""))
        slots = [EQ._slot_of(u) for u in uids[2:]]
        found = [N.find(conn.state, sl) for sl in slots]
        eq = equipped(conn)
        if (not target[1] or len(slots) > max_mats or len(set(slots)) != len(slots) or target[3] in slots
                or any(rec is None or sl in eq for sl, (_, rec) in zip(slots, found))):
            return None, []
        return target, [(sl, N.key_iid(k), level_of(rec)[0]) for sl, (k, rec) in zip(slots, found)]

    def afford(conn, mats, curr, items):
        if not CN.can_pay(conn.state, list(curr.items())):
            return E.NO_CURRENCY
        used = {}                                    # 费用物品和素材是同一种时，素材那几个不能再算进持有数
        for _, i, _ in mats:
            used[i] = used.get(i, 0) + 1
        eq = equipped(conn)
        return E.OK if all(N.count(conn.state, i, eq) - used.get(i, 0) >= n for i, n in items.items()) else E.NO_ITEMS

    def charge(conn, what, mats, curr, items, extra_slots=()):
        """扣素材（和 extra_slots）、费用物品、货币，返回 (145 变化, 货币更新)。
        afford 刚校验过够扣，扣不成是 bug：把物品和货币还原成扣之前的样子，返回 None，调用方回失败。"""
        before = {k: copy.deepcopy(conn.state[k]) for k in ("items", "currencies") if k in conn.state}
        eq = equipped(conn)
        took = [N.take_slot(conn.state, sl, 1, eq) for sl in [m[0] for m in mats] + list(extra_slots)]
        took += [N.take(conn.state, i, n, eq) for i, n in items.items()]
        paid, updates = CN.spend(conn.state, list(curr.items()))
        if not (paid and all(ok for ok, _ in took)):
            conn.state.update(before)
            log.error("%s：校验通过但扣除失败，已还原", what)
            return None
        return [c for _, cs in took for c in cs], updates

    def send(conn, updates, changes):
        for j in updates:
            conn.push(C_CURRENCY, uint32=[[CN.UPDATE]], sint32=[[]], strings=[[j]])
        if changes:
            u32_, u64_, strs_ = N.change_rpcs(conn.state, changes, equipped(conn))
            conn.push(C_BACKPACK, uint32=u32_, uint64=u64_, strings=strs_)

    def request(u32, u64, strs):
        rid_req = u64[0][0] if u64 and u64[0] else 0
        return rid_req, (list(u32[1]) if len(u32) > 1 else []), (list(strs[0]) if strs and strs[0] else [])

    def enhance(conn, u32, u64, s32, strs):
        rid_req, args, uids = request(u32, u64, strs)
        target, mats = inputs(conn, args, uids)
        err, plan, lv_up = E.FAIL, None, 0
        if target:
            tiid, trec, mode, tslot, owner = target
            plan = rules.plan(tiid, *level_of(trec), [(i, lv) for _, i, lv in mats])
            err = plan[0] if plan[0] != E.OK else afford(conn, mats, plan[1], plan[2])
        charged = charge(conn, "装備強化", mats, plan[1], plan[2]) if err == E.OK else None
        err = E.FAIL if err == E.OK and charged is None else err
        if err == E.OK:
            _, _, _, nlv, nxp = plan
            changes, updates = charged
            lv_up = int(nlv > level_of(trec)[0])
            e = trec.setdefault("attr", {}).setdefault("enhancement", {})
            e["level"] = {**(e.get("level") or {}), "id": rules.levels(tiid)[0], "lv": nlv, "xp": nxp}
            for key in BC.enhanced(design.row("item", tiid)):               # 达成时会存盘，所以放在结果写好之后
                achv.bump(conn, key)
            Q.persist(conn)
            if mode == "bag":
                changes.append(N.change(trec, tiid, equipped(conn)))
            send(conn, updates, changes)
            if mode == "worn":
                EQ._push_after_enh(conn, trec, mode, tslot, tiid, owner)
        EQ._reply(conn, EQ._REPLY_ENHANCE, rid_req, 0, err, lv_up)
        log.info("装備強化：目标 %s 素材 %s → %s，错误码 %d", uids[1:2], [m[1] for m in mats], plan and plan[3:], err)

    def recreate(conn, u32, u64, s32, strs):
        rid_req, args, uids = request(u32, u64, strs)
        keep = len(args) > 2 and args[2] == 1
        ok_args = len(args) > 2 and args[2] in (0, 1)            # ≥ 20 是旧实现自创的「改造」，不迁移
        target, mats = inputs(conn, args, uids) if ok_args else (None, [])
        err, result = E.FAIL, 0
        if target:
            tiid, trec, mode, tslot, owner = target
            err, curr, items, result = remake.plan(tiid, level_of(trec)[0], [i for _, i, _ in mats], keep)
            if err == E.OK:
                err = afford(conn, mats, curr, items)
        charged = charge(conn, "装備錬成", mats, curr, items, [tslot] if mode == "bag" else []) if err == E.OK else None
        err = E.FAIL if err == E.OK and charged is None else err
        if err == E.OK:
            changes, updates = charged
            extra = (trec.get("attr") or {}).get("eq_extra_attr")
            # 穿着的錬成后还穿在身上，装備回数 = 产出的初始回数 − 1（客户端 GetEquippedTimesAfterRecreate）
            attr = wear.attrs(result, {"eq_extra_attr": copy.deepcopy(extra)} if keep and extra else {},
                              wear.after_recreate(result) if mode == "worn" else None)
            if mode == "bag":
                changes += N.grant(conn.state, bag_rules, result, 1, bool(conn.state.get("dungeon_instance")),
                                   attr, equipped(conn))
            else:
                trec["iid"], trec["attr"] = result, attr          # 还穿在原角色身上，槽号（客户端 uid）不变
            for key in BC.remade(design.row("item", tiid)):
                achv.bump(conn, key)
            Q.persist(conn)
            send(conn, updates, changes)
            if mode == "worn":
                EQ._push_after_enh(conn, trec, mode, tslot, result, owner)
            EQ._reply(conn, EQ._REPLY_RECREATE, rid_req, 0, err, result)
        else:
            EQ._reply(conn, EQ._REPLY_RECREATE, rid_req, 0, err)
        log.info("装備錬成：目标 %s 素材 %s keep=%s → %s，错误码 %d", uids[1:2], [m[1] for m in mats], keep, result, err)

    EQ._enhance, EQ._recreate = enhance, recreate


def install_level(design):
    """等级同步 512 统一由 services/level 拼：旧代码升级、发角色后推的也走它。"""
    import handlers as H

    def h_level(conn, u32=(), u64=(), s32=(), strs=()):
        for index, body, texts in LV.messages(design, conn.state):
            conn.push(index, uint32=body, strings=texts)

    H.h_level, H.push_level_sync = h_level, h_level


def install_identify(design):
    """鉴定（S_BACKPACK 27）：旧 handlers 的 27 分支照旧调 rewards.identify_all，把它换成按原版规则（services/rewards.identify）。
    容器来自玩家背包，所以按手游 item 表和手游的 giftbox / itemdrop 解析（和 install_rewards 不同：那边的 id 来自旧实现 PC 表）。
    一叠里每个容器各抽一次；先把全部容器解析完，再扣容器、再发奖（解析不了的容器留着不扣；
    要出角色而角色栏放不下、或角色表里没有的，那一叠也留着不扣）。
    发放走旧 grant_result（货币、物品已经是新实现；鉴定能直接出角色——188 种容器、みっしぃ推薦等——角色等第 3 组）。"""
    import items as IT
    import player_data as PD
    import rewards as RW
    from .modules import backpack as BP
    from .services.rewards import Rewards
    items, known, r = design.table("item"), design.table("role"), Rewards(design.table("giftbox"), design.table("itemdrop"))

    def identify_all(conn):
        totals, lines, used = {"currency": {}, "items": {}, "roles": {}}, [], []
        slots_left = PD.role_slots_left(conn)                 # 角色栏：每个角色实例占一格（複製体也占）
        for key, rec in sorted((conn.state.get("items") or {}).items(), key=lambda kr: kr[1]["slot"]):
            if rec.get("bp") != BP.REMAINS:
                continue
            iid = BP.key_iid(key)
            got = [r.identify(items.get(iid, {})) for _ in range(rec["a"])]
            if any(g is None for g in got):
                log.warning("鉴定：%d 不是能解析的容器，保留", iid)
                continue
            roles = [rid for g in got for rid, n in g["roles"].items() for _ in range(n)]
            if len(roles) > slots_left or any(rid not in known for rid in roles):       # 这一叠不鉴定、不扣
                log.warning("鉴定：%d 要出角色 %s，角色栏不够（剩 %d）或表里没有这个角色，保留", iid, roles, slots_left)
                continue
            slots_left -= len(roles)
            for g in got:
                RW.merge_into(totals, g)
            used.append((rec["slot"], rec["a"]))
            lines.append("  %d x%d" % (iid, rec["a"]))
        if not used:
            return None, None
        for slot, n in used:
            if not IT.take_slot(conn, slot, n):              # 刚解析过、在状态锁里，不会失败；失败就整次不发
                raise RuntimeError("鉴定：扣容器失败（槽 %d）" % slot)
        RW.grant_result(conn, totals, tag="鉴定")
        return {"identify": {"item": {str(k): v for k, v in totals["items"].items()},
                             "currency": {str(k): v for k, v in totals["currency"].items()},
                             "role": {str(k): v for k, v in totals["roles"].items()}}}, lines

    RW.identify_all = identify_all
    RW.identify_container = lambda iid: r.identify(items.get(int(iid), {}))


def install_backpack(design):
    """旧实现到处调 legacy/items.py 的 grant / take / count / remove / take_slot：换成新实现（modules/backpack.py）。
    items.py 里没换的函数（卖却、移动、拆叠层、石英强化等）也按模块名调这些，所以一起走新规则。
    还留在旧代码里的：星石（每颗独立实例 + 星盘推送，第 3 组）照旧走旧 grant；装备的强化块（attr.enhancement，
    客户端显示装备回数 / 强化等级要用）按原版补（services/equipment.Wear.attrs：已有的回数不动，没有的给表里的初始回数）；
    旧代码别处（登录时整理背包、拼角色数据）也调 equip._normalize_eq_attrs 补这个块，原来一律写 −1（不限回数），一起换掉。
    离开探索地自动搬回倉庫是原作者加的，关掉。穿脱装备（33）在新模块。"""
    import achv
    import equip as EQ
    import handlers as H
    import items as IT
    import quests as Q
    from .ids import C_BACKPACK
    from .modules import backpack as N
    from .services.equipment import Wear
    rules, legacy_grant, wear = N.Rules(design), IT.grant, Wear(design)
    EQ._normalize_eq_attrs = lambda attr, tiid=0: wear.attrs(int(tiid or 0), attr)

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
        if rules.row(iid).get("_class") in N.EQUIP_CLASSES:
            attr = wear.attrs(iid, attr)
        changes = N.grant(conn.state, rules, iid, amount, bool(conn.state.get("dungeon_instance")), attr, eq(conn))
        IT._acc_loot(conn, "item", iid, amount)          # 副本战利品记账（通关报告用），落盘前记上
        Q.persist(conn)
        if push:
            send_changes(conn, changes)
        if iid in N.COUNTED:
            achv.sync_progress(conn)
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


def install_gacha(design):
    """旧的抽卡（cmd 1，4e-2 接管前）、成就和任务完成还在用旧的卡池清单（PC 版的池号）：换成新规则（services/gacha_pools，手游 gacha_box 表），
    抽卡后重发的有效池清单、线上规则的开放校验才和新模块的 5 一致；任务完成时的解锁推送也改成按手游表推 11（行）和 14（池）。
    注意：手游新增的池（30xxx）旧抽卡抽不出东西，要等 4e-2。"""
    import handlers as H
    from datetime import datetime
    from .core.clock import JST, business_day
    from .ids import C_GACHA
    from .services import gacha_pools as GP

    def valid_ids(conn):
        at = datetime.now(JST)
        return GP.valid_ids(design, conn.state, at.strftime("%Y%m%d%H%M"), business_day(at))

    def push_unlocks(conn, qid=None):
        rows, boxes = GP.unlocked_rows(design, conn.state), GP.unlocked_boxes(design, conn.state)
        if conn.state.get("gacha_unlock_sig") == [rows, boxes]:
            return 0
        conn.state["gacha_unlock_sig"] = [rows, boxes]
        for index, ids in ((11, rows), (14, boxes)):
            for i in ids:
                conn.push(C_GACHA, uint32=[[index], [0, int(i)]], strings=[[]])
        return len(rows) + len(boxes)

    H._valid_gacha_box_ids, H.push_gacha_unlocks = valid_ids, push_unlocks


def install_leveling(design):
    """分队等级：每级要的经验用手游的表（旧实现带的是 PC 的，Lv3 起就不一样）；更新消息用手游的格式；GM 直接设等级时 AP 上限随等级变，推一条 AP 更新让 HUD 刷新（不回满）。"""
    import leveling as L
    from .ids import C_ENERGY
    from .services import energy as N
    row = design.row("level", LV.PLAYER_ROW)
    L._CURVE = {row["_lvMin"] + i: design.row("level_ival", row["_ivalIdStart"] + i)["_xpCap"] for i in range(row["_lvMax"] - row["_lvMin"] + 1)}
    rules, set_level = N.Rules(design), L.set_level

    def wrapped(conn, lv, xp=0):
        lv = set_level(conn, lv, xp)
        N.get(conn.state, rules, N.ACTION, time.time())
        conn.push(C_ENERGY, uint32=[[N.UPDATE], []], strings=[[N._json(conn.state, rules, N.ACTION, time.time())]])
        return lv

    def push_update(conn):
        index, u32, strs = LV.player_update(conn.state)
        conn.push(index, uint32=u32, strings=strs)

    L.set_level = wrapped
    L.push_update = push_update


def install_dungeon_floors():
    """旧实现按 PC 的 section 表算「这一局的楼层」（dungeon.floors_of）。地城进出已由新模块接管（modules/dungeon），
    它把这一局的楼层名经 dungeon_mirror 写进 dungeon_floor_names：有就用它，旧实现的当前层、头目战判定、打怪记账都对上手游的楼层。"""
    import dungeon as D
    original = D.floors_of

    def floors_of(conn):
        names = conn.state.get("dungeon_floor_names") if conn is not None else None
        return list(names) if names else original(conn)

    D.floors_of = floors_of


def install_currency():
    """旧实现的商店、扭蛋、训练、副本等还在调 legacy/currency.py：换成新实现（services/currency.py）。
    旧 grant 顺带做的两件事（副本战利品记账、米拉的每日成就计数）属于旧实现的其他模块，留在这里照做。"""
    import achv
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


def install_achievement(design):
    """旧实现的成就计数（授予、进度、通知）读奖励、分数、通知文案、门槛的元数据：从 PC 表导出的 achv_meta.json 换成手游表
    （两边有 284 处奖励对不上）。达成的判定（progress_map、各处 bump / grant）还是旧实现的，
    日間成就、週間レイドバトル的进度和週間、月間的门槛换成手游表的（services/achievement：旧实现的表是 PC 版的，几个 id 在手游上是别的成就）。"""
    import achv as A
    rows = design.table("achievement")
    from .services import beginner_carnival as BC
    from .services.achievement import POWER, WEEKLY_RAID, cumulative_needs, daily_ids, daily_progress, notification_of, on_mobile, reward_of, weekly_raid_progress
    legacy_daily, progress, needs = A.DAILY_ALL_IDS, A.progress_map, cumulative_needs(design)

    def progress_map(conn):
        old = progress(conn)
        prog = on_mobile(design, {k: v for k, v in old.items() if k not in legacy_daily})
        prog.update(daily_progress(design, A._daily(conn).get("counts") or {}))
        prog.update(weekly_raid_progress(design, A._period(conn, "week").get("counts") or {}))
        prog.update({i: (int((conn.state.get(book) or {}).get(key) or 0), need) for i, (book, key, need) in needs.items()})
        try:
            prog.update(BC.progress(design, conn.state, old.get(POWER[1], (0, 0))[0]))
        except Exception:                                                       # 别的成就照算
            log.exception("フェスティバル的进度算不出来")
        return prog

    def on_daily_quest(conn):
        """旧 quests.complete 完成每日任务时调它，旧 achv 里没有这个函数。"""
        week = A._period(conn, "week")["counts"]
        week["w_dailyquest"] = int(week.get("w_dailyquest") or 0) + 1
        A.on_daily(conn, "d_quest")
        A.bump(conn, "cum_daily_quest")

    def trained(conn, total, daily, n):
        conn.state[total] = int(conn.state.get(total) or 0) + n
        A.on_daily(conn, daily, n)

    A.on_daily_quest = on_daily_quest
    A.on_train = lambda conn: trained(conn, "char_train_count", "d_char", 1)          # 旧实现把角色训练也记成熟練度訓練
    A.on_proficiency = lambda conn, n: trained(conn, "train_count", "d_prof", n)

    A.DAILY_ALL_IDS = frozenset(daily_ids(design))
    A.WEEKLY_ALL_IDS = A.WEEKLY_ALL_IDS | frozenset(WEEKLY_RAID)                # 换周时撤销
    A.progress_map = progress_map
    rewards = {i: reward_of(design, i) for i in rows}
    meta = {"rewarded_ids": [i for i, r in rewards.items() if r],
            "rewards": {str(i): list(r) for i, r in rewards.items() if r},
            "points": {str(i): r["_rewardPoint"] for i, r in rows.items() if r["_rewardPoint"]},
            "notifications": {str(i): r["_achvNotification"] for i, r in rows.items() if r["_achvNotification"]},
            "check_counts": {str(i): r["_checkCount"] for i, r in rows.items() if r["_checkCount"]}}
    A._load_meta = lambda: meta
    drop_note, notes = A._remove_reward_notification, {}
    for i, r in rows.items():
        if r["_achvNotification"] and rewards[i]:
            notes.setdefault(r["_achvNotification"], set()).add(i)

    def waiting(conn, nid, but=0):
        """共用通知 nid 的成就里还有达成了没领的（実績チャレンジ和它的 Bonus UP 四条共用一个）。"""
        done, claimed = conn.state.get("achievements") or {}, conn.state.get("achv_rewarded") or ()
        return any(i != but and str(i) in done and i not in claimed for i in notes.get(nid, ()))

    def remove_note(conn, aid):
        if not waiting(conn, notification_of(design, aid), int(aid)):
            drop_note(conn, aid)

    def ensure_notes(conn):
        """登录时补齐：有没领的就该挂着通知，都领了的清掉。返回补了几条。"""
        import notifications as NF
        added = 0
        for nid in notes:
            want, there = waiting(conn, nid), NF.has(conn, nid)
            if want and not there:
                NF.add(conn, nid)
                added += 1
            elif there and not want:
                NF.remove(conn, nid)
        return added

    A._remove_reward_notification, A.ensure_reward_notifications = remove_note, ensure_notes


def install_monster_book(design):
    """旧实现的开战、胜利、副本和桥（_battle_count）调的是 legacy/battlestats.py：换成新实现。
    和旧实现一样不在这里落盘（战斗流程自己会存）。登录时的旧档迁移（backfill、migrate_book_ids）在 LegacyConn.after_login 里照做。"""
    import battlestats as BS
    from .ids import C_MONSTER_BOOK
    from .modules import monster_book as N
    known = N.entries(design)

    def push(conn, pushes):
        for u32, strs in pushes:
            conn.push(C_MONSTER_BOOK, uint32=u32, strings=strs)

    def mobs(conn):
        return conn.state.get("battle_mobs") or {}

    def roles(conn):
        return [int(r) for r in mobs(conn).get("roles") or []]

    def watch_role(conn, rid, push_now=True):
        rid = int(rid or 0)
        if rid > 0:
            pushes = N.watch(BS.book(conn), rid)
            if push_now:
                push(conn, pushes)
        return rid

    BS.bump = lambda conn, key, n=1: push(conn, N.count(BS.stats(conn), {key: int(n)}))
    BS.dungeon_clear = lambda conn: push(conn, N.count(BS.stats(conn), {"dungeon": 1}))
    BS.battle_start = lambda conn: push(conn, N.count(BS.stats(conn), {"total": 1, **N.opening(design.row("mob_group", mobs(conn).get("group")) or {})})
                                        + N.meet(BS.book(conn), known, roles(conn)))
    BS.battle_win = lambda conn: push(conn, N.count(BS.stats(conn), {"victory": 1, "boss": int((mobs(conn).get("cls") or 0) >= N.BOSS)}))
    BS.watch_role = watch_role
    BS.record_payload = lambda conn: N.record(BS.stats(conn))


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


STORY_DELAY = 1.5                                    # 秒。客户端收到战斗结算之后切回街区要一会儿，剧情晚一点发
GACHA_DELAY = 20                                     # 秒。抽卡之后隔这么久才开下一个教学：翻卡动画约 10 秒，指引在抽到的角色那一页上开会挡住「確認」


def install_training(design):
    """旧实现的战斗训练胜利收尾（training.after_battle）之后：
    - 把这一关记进「已通关」（services/training_event）并落盘：客户端判没有任务的关卡是否通关、下一关的前置，都看同步里的 reward；
    - 没有任务的关，第一次通关发 _clearGift（クリア奖励）：有任务的关由任务的报酬触发器发，没有任务的没人发。_rushGift（每次通关的奖励）旧收尾本来就发。"""
    import achv
    import quests as Q
    import rewards as RW
    import training as T
    from .services import beginner_carnival as BC
    from .services import training_event as TE
    from .services.rewards import Rewards
    rewards = Rewards(design.table("giftbox"), design.table("itemdrop"))    # 旧实现的礼盒表是 PC 版的，手游的关卡奖励礼盒（3xxxx / 4xxxx）它查不到
    on_training_clear = achv.on_training_clear

    def training_clear(conn, row=None):
        for key in BC.stage_cleared(row) if row else ():
            achv.bump(conn, key)
        return on_training_clear(conn, row)

    achv.on_training_clear = training_clear
    original, original_rush, original_stage = T.after_battle, T._grant_stage_rewards, T.stage

    def after_battle(conn, battle_tid):
        stage = int((conn.state.get("quickbattle") or {}).get("te") or 0)          # 旧函数会把它清掉，先取
        row = design.row("training_event", stage) if stage else None
        first = bool(row) and not row["_quest"] and str(stage) not in (conn.state.get("training_cleared") or {})
        done = original(conn, battle_tid)
        if done and stage:
            TE.mark_cleared(conn.state, stage)                                   # 先记通关再发奖：发奖中途出错或停服，重打也不会再发一遍初回奖励
            if first and row["_clearGift"]:
                try:
                    RW.grant_result(conn, rewards.resolve(row["_clearGift"], force=1), tag="训练初回通关")
                except Exception:
                    log.exception("训练关 %s 的初回奖励 %s 发放失败", stage, row["_clearGift"])
            Q.persist(conn)
        return done

    def grant_stage_rewards(conn, srow):
        res = rewards.resolve(srow.get("_rushGift") or 0, force=1) if srow.get("_rushGift") else None
        if res and any(res.values()):
            RW.grant_result(conn, res, tag="训练礼盒%s" % srow["_rushGift"])
            T._log("> [训练] 关卡礼盒 %s 发放：%s" % (srow["_rushGift"], RW.result_summary(res)))
            return
        original_rush(conn, srow)

    def stage_row(tid):
        return design.row("training_event", int(tid)) or original_stage(tid)      # 旧关卡表是 PC 版的：手游新增的关（4xxx 等）它查不到，同号的关礼盒号也可能不同；设计表优先

    T.after_battle = after_battle
    T._grant_stage_rewards = grant_stage_rewards
    T.stage = stage_row


def install_orbment(design):
    """导力器由新模块管（modules/orbment.py）。旧代码里拼导力器同步的函数（角色有增减后补发用）换成新的拼法。"""
    import handlers as H
    from .services.orbment import Orbments
    H._orbment_payload = lambda conn: Orbments(design).payload(conn.state)[0]


def install_role(design):
    """角色由新模块管（modules/role.py）：
    - 同步：旧代码发角色、觉醒之后会自己重推一遍（handlers.push_role_sync，二十多处调用），换成用同一个函数拼、直接发出去；
    - 单个角色的刷新 561（push_role_update / push_role_update_uid / push_role_got）也由新模块拼；
    - 角色实例的增减（player_data 的 grant_role / add_role_dupe / consume_role_instance）和栏位满的提示换成新实现。
      发新角色时旧实现管的连带动作（等级同步、成就）还在这里调旧代码。
    旧代码按模块名调这些函数，换掉模块属性就全换了。GM 工具的批量发角色（grant_roles_bulk）不动。"""
    LegacyConn.design = design
    import achv
    import airship
    import handlers as H
    import player_data as PD
    import quests as Q
    from .modules import role
    from .net.frame import MSG_RPC
    from .net.rpc import Rpc, encode_rpcs

    def send(conn, msgs):
        conn.out([(MSG_RPC, encode_rpcs([Rpc.make(index, u32=u32, strs=strs)])) for index, u32, strs in msgs])

    def push(conn):
        teams, msgs = role.sync_messages(design, conn.state, conn.providers())
        if teams != conn.state.get("teams"):
            conn.state["teams"] = teams
            Q.persist(conn)
        send(conn, msgs)

    def push_update(conn, uids, source=role.NORMAL):
        msg = role.update_message(design, conn.state, uids, source, getattr(conn, "_role_extra", None))
        if msg:
            send(conn, [msg])
        return msg is not None

    def notify_full(conn):
        send(conn, [role.full_message()])

    def grant_role(conn, role_id, join_team=False, push_level=True):
        rid = int(role_id)
        result = role.grant(conn.state, rid, story=join_team)
        if result == role.FULL:
            log.warning("角色栏已满（%d），不发角色 %d", role.capacity(conn.state), rid)
            PD.notify_role_full(conn)
        if result != role.NEW:
            return False
        if push_level:                               # 新角色要有等级实体，否则点训练面板客户端抛 LevelException
            try:
                H.push_level_sync(conn)
            except Exception:
                log.exception("发角色后推等级同步失败")
        for hook in (lambda: achv.on_daily(conn, "d_role_get"), lambda: achv.on_role_get(conn, rid)):
            try:
                hook()
            except Exception:
                log.exception("发角色的成就计数失败")
        return True

    H.push_role_sync = push
    H.push_role_update = lambda conn, rids: push_update(conn, [PD.base_uid_of(conn, int(r)) for r in rids])
    H.push_role_update_uid = lambda conn, uid: push_update(conn, [str(uid)])
    H.push_role_got = lambda conn, rids: push_update(conn, [PD.base_uid_of(conn, int(r)) for r in rids], role.ITEM_DROP)
    PD.grant_role = grant_role
    PD.add_role_dupe = lambda conn, rid, count=1, uid=None: role.add_dupes(conn.state, int(rid), count, uid)
    PD.consume_role_instance = lambda conn, rid, uid: role.consume(conn.state, int(rid), str(uid or ""))
    PD.notify_role_full = notify_full
    PD.role_capacity = lambda conn: role.capacity(conn.state)
    airship.OLD_SAVE_RANK = 0                        # 新旧代码谁先建飞行船数据都一样


def add_save_keys(store, keys):
    """新模块的存档键：旧实现 restore 按 SAVE_KEYS 装回，Store 按自己的键写出，两边都要加。"""
    import quests as Q
    store.add_keys(keys)
    Q.SAVE_KEYS = tuple(store.keys)


ARRIVALS = [MODULES["exploration"].up[k] for k in ("Sync", "SwitchCity", "UpdateLocation")]         # 客户端到了街区 / 换了城市


class LegacyConn(GS.Conn):
    design = None                                    # install_role 设（新模块拼同步数据要用）
    snapshot = False                                 # 这条请求处理完就存一份战斗，不等下一个 109
    quitting = False                                 # 強制終了了，客户端正在重启，旧实现的定时器也别再推
    store = None                                     # 登录的账号的 Store（会话层设）
    teller = None                                    # 会话层设的 fn(ask, *args)：剧情引擎做一件事
    skip_quests = frozenset()                        # 不做的教学任务，接到就完成（配置 skip_tutorials）
    opener = None                                    # 会话层设的 fn(spec, side) → 开成没有：重写的战斗开场

    def __init__(self, addr, out):
        super().__init__(None, addr)                 # 只设属性、登记到 ACTIVE_CONNS（GM 触发要用），不 start
        say = lambda text: log.info("%s:%d %s", addr[0], addr[1], text)
        self._shared = RW.Shared()
        self._up = RW.Upstream(say, self._shared)
        self._down = RW.Downstream(say, self._shared)
        self.out = out                               # 直接发给手游（不经 rewrite 改写）；任何线程都可以调
        self.lock = STATE_LOCK                       # 会话层处理每个上行消息时持有
        self.resuming = False                        # 登录时有可以续的战斗 / 地城，还没等到客户端选继续还是放弃

    def providers(self):
        """新模块还要向旧实现要的东西（Ctx.legacy）。每迁走一块就删掉对应的一项。"""
        import handlers as H
        import player_data as PD
        state = self.state

        def capacity():
            # 客户端 MaxNumber = additional_number + max_number，MaxCapacity = additional_number + 200
            H._ensure_role_fit(self)                 # 旧档一次性迁移：栏位垫到装得下现有角色
            return role_module.capacity(state) - H._ROLE_CLIENT_ADDITIONAL, H._ROLE_CLIENT_ADDITIONAL

        return {
            "role_extra": self._role_extra,
            "craft_data": self.craft_book,
            "capacity": capacity,
            "deployment": lambda: PD.deploy_slots(self),
            "team": lambda: PD.team_order_json(self),
            "save_team": self._save_team,
            "save_deployment": self._save_deployment,
            "off_ship": self._off_ship,
            "orbment_resync": self._orbment_resync,
            "fit_quartz": self._fit_quartz,
            "behavior": self._behavior,
            "level_messages": self._level_messages,
            "trained": self._trained,
            "roles_teams": lambda saved: role_module.load_teams(saved, PD.team_order_json(self), PD.deploy_slots(self)),
            "roles_sync": lambda teams: role_module.sync_messages(self.design, state, self.providers(), teams)[1],
            "role_named": self._role_named,
            "achv_progress": self._achv_progress,
            "shop_bought": self._shop_bought,
            "ap_bought": self._ap_bought,
            "gacha_drawn": self._gacha_drawn,
            "achv_manual": self._achv_manual,
            "achv_claimed": self._achv_claimed,
            "roles_got": self._roles_got,
            "member_attrs": self._member_attrs,
            "team_roles": self._team_roles,
            "team_members": self.team_members,
            "dungeon_mirror": self._dungeon_mirror,
            "dungeon_battle": lambda uid, spec: FIN.open_dungeon(self, uid, spec),
            "battle_over": lambda battle: FIN.over(self, battle),
            "battle_closed": lambda: FIN.closed(self),
            "battle_count": self._battle_count,
            "battle_again": self._battle_again,
            "battle_quit": lambda battle: FIN.force_quit(self, battle),
            "tower_battle": self._tower_battle,
            "tower_challenged": lambda: self._achv(("on_daily", TOWER_DAILY_KEY),),
            "raid_battle": lambda spec: FIN.begin(self, spec),
            "kit_battle": self._kit_battle,
            "dungeon_cleared": self._dungeon_cleared,
            "advanced": self._advanced,
            "disbanded": self._disbanded,
            "after_sync": self._push_star_plates,
            "airship_counts": self._airship_counts,
            "expedition_done": self._expedition_done,
            "training_enter": self._training_enter,
            "training_prepare": self._training_prepare,
            "training_run": self._training_run,
            "training_rushed": self._training_rushed,
            "achv_sync": lambda: self._achv(("sync_progress",)),
            "quartz_upgraded": lambda master: self._achv(("bump", "cum_quartz"), ("on_daily", "d_quartz"), *[("bump", "cum_quartz_master")] * master),
            "slot_unlocked": lambda: self._achv(("bump", "cum_slot_open"),),
            "resume_load": self._resume_load,
            "resume_drop": self._resume_drop,
            "resume_battle": self._resume_battle,
            "team_condition": lambda: LR.condition(self),
            "exploration_sync": self._exploration_sync,
            "liberl_entered": self._liberl_entered,
            "skip_quests": lambda: self.skip_quests,
            "quest_heal": self._quest_heal,
            "quests_finished": self._quests_finished,
            "story_battle": self._story_battle,
            "player_exp": self._player_exp,
            "event_shop": self._event_shop,
            "team_power": self._team_power,
            "guild_progress": self._guild_progress,
        }

    def push(self, index, uint32=None, uint64=None, sint32=None, strings=None):
        if self.quitting:
            return
        super().push(index, uint32=uint32, uint64=uint64, sint32=sint32, strings=strings)

    def _resume_load(self, run):
        """继续：装回掉线时的会话状态，返回是不是在战斗里。地城里没存下状态的（刚进本就断了）只补旧实现的地城键。"""
        battle = LR.load(self)
        if run and self.state.get("dungeon_instance") != run["instance"]:
            self._dungeon_mirror(run)
        return battle

    def _resume_battle(self):
        """续战要推的消息；拼不出来就放弃这一场，返回空的，让客户端回到楼层 / 街区。"""
        try:
            return LR.battle_messages(self)
        except Exception:
            log.exception("续战拼不出来，放弃这一场")
            if (self.state.get("battle_mobs") or {}).get("source") in FIN.KITS:
                self._kit_settle(self.state[BS.FIGHT])
            FIN.drop(self)
            LR.drop(self)
            return []

    def _resume_drop(self, run):
        """放弃：这一场 / 这一局不算，地城的照离开地城收尾；試練の道、武術大会的算撤退。"""
        fight = RS.thaw(self.state[RS.KEY]).get(BS.FIGHT) if self.state.get(RS.KEY) else None
        if fight and "kits" in fight["waves"][0]:
            self._kit_settle(fight)
        LR.drop(self)
        if run:
            self._dungeon_mirror(None)

    def story(self, ask, *args):
        """剧情引擎做一件事。"""
        return self.teller(ask, *args)

    gacha_timer = None

    def story_later(self, delay=STORY_DELAY):
        """过一会儿看看有没有步骤的条件满足了（打够了魔兽、拿到了东西）、有没有教学该开：客户端回到街区以后才播得了剧情。"""
        def settle():
            busy = self.state.get("in_battle") or self.state.get(DG.RUN) or self.state.get("story_battle_clearing")
            if self in GS.ACTIVE_CONNS and self.store is not None and not self.quitting and not busy:       # 断线了的下次登录再说
                self.story("refresh")
        timer = threading.Timer(delay, settle)
        timer.daemon = True
        timer.start()
        return timer

    def _quest_heal(self):
        """任务同步之前按进度补成就。"""
        self._achv(("sync_level", True), ("sync_tutorial", True), ("sync_progress", True))

    def _quests_finished(self, qids):
        """任务完成之后旧实现管的连带：成就、扭蛋解锁。"""
        import achv
        import handlers as H
        import quests as Q
        for qid in qids:
            hooks = [lambda: H.push_gacha_unlocks(self, qid)]
            if self.design.row("quest", qid)["_type"] == QUEST.DAILY:
                hooks.append(lambda: achv.on_daily_quest(self))
            if qid in Q.QUEST_ACHV:
                hooks.append(lambda: achv.grant(self, [Q.QUEST_ACHV[qid]]))
            if qid == Q.Q101:                                             # 序章剧情播完：客户端没有可以回的场景，要送进城
                hooks.append(lambda: threading.Timer(STORY_DELAY, FIN.to_city, (self,)).start())
            for hook in hooks:
                try:
                    hook()
                except Exception:
                    log.exception("任务 %s 完成后的连带出错", qid)
        if qids:
            try:
                achv.sync_tutorial(self)
            except Exception:
                log.exception("新人訓練成就出错")
            Q.persist(self)

    def _story_battle(self, tid):
        """剧情触发器开战：等客户端收到触发器应答、收掉剧情再开。"""
        threading.Timer(0.2, FIN.open_story, (self, tid)).start()

    def _player_exp(self, amount):
        import leveling
        leveling.add_xp(self, amount)
        leveling.push_update(self)

    def _event_shop(self, event):
        import shops
        return shops.event_shop_trigger(event)

    def _exploration_sync(self):
        import resume_state
        u32, strs = CT.sync(self.design, self.state, time.time(), resume_state.should_reconnect(self))
        self.push(C_EXPLORATION, uint32=u32, strings=strs)

    def _training_enter(self):
        """打开训练活动面板（同步）时旧实现先做的事：结算上一场战斗挂起的奖励和任务、每日次数复位（落盘）。"""
        import quests as Q
        import training as T
        T._flush_pending(self)
        if T._rollover_daily(self):
            Q.persist(self)

    def _training_rushed(self, te, times, exp):
        """扫荡（新模块已经发完奖励、扣完东西）之后旧实现要做的：分队经验和等级推送、通关计数（戦闘訓練 3471 系 / 週間 9212 等，扫荡也算通关，每回一次）。
        旧实现原来就是这么做的；每一项出错只记日志，不影响别的。"""
        import achv
        import leveling
        import quests as Q
        import training as T
        row = T.stage(te) or {}
        try:
            if exp:
                leveling.add_xp(self, exp)
                leveling.push_update(self)
        except Exception:
            log.exception("扫荡 %s 的分队经验发放失败", te)
        for _ in range(times):
            try:
                achv.on_battle_clear(self)
                achv.on_training_clear(self, row)
            except Exception:
                log.exception("扫荡 %s 的成就计数失败", te)
        self._achv(("bump", "cum_rush", times))
        Q.persist(self)

    def _training_prepare(self, te):
        """进训练关（Execute）之后旧实现要做的、必须赶在应答之前的：接这一关的任务（客户端要先认识它，之后的完成推送才不会被丢），记下进行中的是哪一关。"""
        import quests as Q
        row = self.design.row("training_event", int(te))
        if row["_quest"]:
            Q.start(self, row["_quest"])
        if row["_type"] == 1:
            self.state["quickbattle"] = {"te": int(te), "quest": int(row["_quest"]), "trigger": int(row["_trigger"])}

    def _training_run(self, te):
        """应答之后：战斗关开战，教学关（_type 0）放教学剧情或直接完成任务。
        敌人组：有触发器取触发器的开战动作，没有触发器（手游 4273 关里 3021 个战斗关）取关卡行的 _action（都在 mob_group 里）；编成在 rules/stage_battles.json。
        战斗背景取触发器的，没有就用默认的。"""
        import design as D
        import quests as Q
        import training as T
        row = self.design.row("training_event", int(te))
        quest, trigger = int(row["_quest"]), int(row["_trigger"])
        if row["_type"] == 1:
            action = D.trigger(trigger) or {}
            group = int(action.get("_aBattleMobGroup") or 0) if trigger else int(row["_action"])
            first, *later = DB.waves(self.design, group, "stage-%d" % row["_id"], DB.rules(DB.STAGES), {}, action.get("_aBattleScene") or DG.BATTLE_SCENE)
            said = (self.design.row("text_jp", row["_newDesc"]) or {}).get("_text") or ""
            FIN.begin(self, {**first, "next": later, "trigger_id": trigger, "source": "training", **DB.stage_rules(said)})
            return
        lesson = T._lesson_trigger(quest, Q.done(self, quest))
        if lesson:
            D.fire_trigger(self, lesson)
        elif quest and not Q.done(self, quest):
            Q.complete(self, quest)

    def _behavior(self, uid, rid):
        """角色实例现在的 RoleBehavior id（0 = 空闲；编成 2 / 3、舱室 11、生产 12、遠征 15）。"""
        import airship as AS
        import player_data as PD
        is_dupe = PD.uid_index(self).get(uid, (rid, "#" in uid))[1]          # 按「是不是本体那一行」，uid 里有 # 的可能是抽卡首只
        info = AS.behavior_info(self, uid, rid, is_dupe)
        return int(info["id"]) if info else 0

    def _level_messages(self):
        return LV.messages(self.design, self.state)

    def _trained(self, result):
        """训练做完后旧实现管的连带：成就计数（训练次数、用咪西训练、角色升级）和存档。"""
        import achv as A
        import quests as Q
        try:
            A.on_train(self)
            if any(rid in A._mishi_roles() for _, rid in result["consumed"]):
                A.on_train_use_mishi(self)
            if result["level"] > result["old_level"]:
                A.on_role_levelup(self, result["id"], result["level"] - result["old_level"], result["level"])
            A.sync_progress(self)
        except Exception:
            log.exception("训练的成就计数失败")
        Q.persist(self)

    def _member_attrs(self, uid, rid):
        """羁绊战力分要的最终能力值（客户端的算法，取整）：{"hp", "str", "ats", "def", "adf", "spd"}；算不出给 None。"""
        kits = self._kits([(rid, uid)])
        if not kits:
            return None
        attrs = Heroes(self.design).sheet(kits[0]["role"], kits[0]["plate"]).attrs
        return {name: int(attrs[a]) for name, a in (("hp", 2), ("str", 6), ("def", 7), ("ats", 8), ("adf", 9), ("spd", 10))}

    def _team_roles(self, run=None):
        """run 这一局（不给就是主编成）的战斗用 RoleData 原型：[[先发], [替补]]，空位和认不出的 uid 跳过。"""
        return [self.battle_roles(row) for row in self.team_members(run)]

    def battle_roles(self, members):
        """[(角色, uid)] → 客户端直接拿来当战斗单位的 RoleData（带战技），按手游的表拼：旧实现的 battle_role_def 读 PC 版的角色表，没有★7、★8。"""
        return [BS.role_data(kit) for kit in self._kits(members)]

    def _kits(self, members):
        """[(角色, uid)] → 战斗单位的原料（BS.kits）；认不出的角色跳过。"""
        known = [m for m in members if self.design.row("role", m[0])]
        return BS.kits(self.design, RoleData(self.design), self.state, known, Crafts(self.design), self.craft_book())

    def craft_book(self):
        """拥有的角色的战技列表（craft_data）。"""
        rows = (self.design.row("role", int(rid)) for rid in owned_roles(self.state))
        return Crafts(self.design).book(self.state, [row for row in rows if row])

    def team_members(self, run=None):
        """[(角色, uid)] 先发、替补各一排：run 这一局的，地城里可能换过人；不给就是主编成。"""
        import player_data as PD
        rid_of = {uid: rid for _, uid, rid in instances(self.state)}
        rows = DG.team_uids(run, json.loads(PD.team_order_json(self)))
        return [[(rid_of[uid], uid) for uid in row if uid in rid_of] for row in rows]

    # 旧实现读的地城状态（战斗、物品进リュック都看它）。新的进出（modules/dungeon）每次变化都经 dungeon_mirror 同步过来。
    # 清理的键和旧实现离本（dungeon.push_exit）清的一致，另加 dungeon_section、dungeon_loot
    LEGACY_DUNGEON_KEYS = ("in_dungeon", "dungeon_instance", "dungeon_section", "dungeon_floor_idx", "dungeon_floor_key", "dungeon_floor_name",
                           "dungeon_floor_names", "dungeon_mob_uid", "dungeon_mob_floor", "dungeon_mob_done", "dungeon_cp", "simple_battle",
                           "used_interacts", "dead_mobs", "dyn_chest", "resume_state", "dungeon_loot", "dungeon_ko", "dungeon_continue", "dungeon_boss_turns")

    def _dungeon_reset(self):
        import dungeon as D
        for key in self.LEGACY_DUNGEON_KEYS:
            self.state.pop(key, None)
        D.clear_entry_ap(self)
        D.strip_chest_keys(self)

    def _dungeon_mirror(self, run):
        """run（services/dungeon 的一局）给旧实现：进本（第 0 层）先清掉上一局残留的键（断线、杀进程后存档里可能还留着），
        进本和下一层时写它的地城键；run 为 None（离开地城）时清掉，并做旧实现离本时的收尾（リュック搬回倉庫）。"""
        state = self.state
        if run is None:
            self._dungeon_reset()
            import items as IT
            IT.move_rucksack_to_storage(self)
            return
        if run["floor"] == 0:
            self._dungeon_reset()
            state.pop(FIN.CONDITION, None)
            state["dungeon_loot"] = {"item": {}, "currency": {}, "role": {}}
        state.update(in_dungeon=True, dungeon_instance=run["instance"], dungeon_section=run["section"], dungeon_floor_idx=run["floor"],
                     dungeon_floor_names=list(run["floors"]), dungeon_floor_name=run["floors"][run["floor"]])

    def _battle_count(self, counts, seen):
        """战斗里发生的事（services/battle/turn.py 的 tally，"cure" 是用了解除异常状态的药）记进成就和戦闘手帳。
        seen：解析过的敌人，图鉴里登记，战斗中的情报面板也看它。这时奖励可能已经发了，出错只记日志。"""
        import achv
        import battlestats
        try:
            total, week = self.state.setdefault("achv_cum", {}), achv._period(self, "week")["counts"]
            for book, keys in ((total, {"scraft": "cum_scraft", "arts": "cum_arts", "dispel": "cum_dispel", "ko": "cum_ko", "cure": "cum_medic", "kill": "cum_kill"}),
                               (week, {"scraft": "w_scraft", "kill": "w_kill"})):
                for what, key in keys.items():
                    if n := counts.get(what):
                        book[key] = int(book.get(key) or 0) + n
            achv.sync_progress(self)
        except Exception:
            log.exception("战斗的成就计数失败：%s", counts)
        try:
            for what, key in (("sbreak", "sbreak"), ("counter", "evade"), ("dispel", "disarm")):
                if n := counts.get(what):
                    battlestats.bump(self, key, n)
            for role in seen:
                battlestats.watch_role(self, role)
        except Exception:
            log.exception("戦闘手帳的计数失败：%s %s", counts, seen)

    def _battle_again(self):
        """续战。"""
        self.state.pop(FIN.RESULT, None)
        self.state["in_battle"] = True
        self.snapshot = True                                        # BC 已经扣了，这时断线也要能接着打

    def _tower_battle(self, quest, team, spec):
        """无限之塔开战（新模块已经扣了钥匙、回了 4097）：先接这一层的任务（客户端要先认识它，打赢后的完成推送才不会被丢；已完成的不重接）。"""
        import quests as Q
        Q.start(self, quest)
        FIN.begin(self, spec, team)

    def _kit_battle(self, spec, side):
        """試練の道、武術大会开战（新模块已经查过、备好双方）。
        武術大会开成了才扣次数或者 BC，马上存一份，这时断线也能接着打；没开成的推结束消息，客户端才离得开 VS 画面。"""
        import quests as Q
        from .services import arena as AR
        from .services import currency as CUR
        opened = FIN.begin(self, spec, side)
        if spec["source"] == AR.KEY:
            st = self.state[AR.KEY]["modes"][str(spec["mode"])]
            if opened:
                self.snapshot = True
                for update in AR.charge(self.design, self.state, st, spec):
                    index, u32, s32, strs = CUR.update_rpc(update)
                    self.push(index, uint32=u32, sint32=s32, strings=strs)
                Q.persist(self)
            else:
                self.arena_done = spec["mode"], AR.settle(st, {**spec, "fight": 0}, None)
                self._kit_end(AR.KEY)

    def _kit_settle(self, battle):
        """試練の道、武術大会打完、撤退、中途放弃：分出胜负就记，不等客户端点完。"""
        import quests as Q
        from .core.clock import SystemClock, business_day
        from .services import conquering as CQ
        spec, won, day = battle["waves"][0], ST.winner(battle), business_day(SystemClock().now())
        if spec["source"] == CQ.KEY:
            st = CQ.roll(self.state.get(CQ.KEY), day)
            CQ.settle(st, battle, won)
            self.state[CQ.KEY] = st
        else:
            self._arena_settle(spec, won, day)
        Q.persist(self)

    def _arena_settle(self, spec, won, day):
        """武術大会：分数、AP、成就和戦闘手帳；结束时要推的留给 _kit_end。"""
        import battlestats
        import energy
        from .ids import C_MONSTER_BOOK
        from .modules import monster_book as MB
        from .services import arena as AR
        st = AR.roll(self.state, spec["mode"], day)
        self.arena_done = spec["mode"], AR.settle(st, spec, won)
        if not spec["fight"]:                                       # 练习、跨了周的
            return
        if won:
            energy.set_energy(self, 1, energy.get(self, 1) + 1)
        for key in ("arena", *(["arena_wins"] if won == ST.PLAYER else [])):
            battlestats.bump(self, key, 1)
        if st["joined"]:                                            # 打到一半跨了周的不看
            for u32, strs in MB.best_rank(battlestats.stats(self), AR.rank(st["score"], AR.passed(st, day)) + 1):
                self.push(C_MONSTER_BOOK, uint32=u32, strings=strs)
        self._achv(("on_daily", "d_tournament"), ("bump", "cum_tournament"))

    def _kit_end(self, source):
        """玩家点完了，客户端回面板之前要的消息。"""
        from .modules import arena as MA
        from .modules import conquering as MC
        from .services import conquering as CQ
        if source == CQ.KEY:
            st = self.state[CQ.KEY]
            for u32, u64, strs in [([[MC.D["BattleEnd"]], [0, st["stage"]]], [[0]], [[]]), *MC.sync_messages(st)]:
                self.push(C_CONQUERING, uint32=u32, uint64=u64, strings=strs)
        else:
            for u32, s32, strs in MA.result_messages(*self.arena_done):
                self.push(C_ARENA, uint32=u32, sint32=s32, strings=strs)

    def _dungeon_cleared(self, exp, instance, section, first):
        """地城通关之后（新模块已经提交了评价、次数、首次 S 的奖励）旧实现管的，照旧实现通关时的顺序：分队经验和等级推送、
        日間「探索地攻略」、成就（週間 9213、首通的 section / 区域成就、新人訓練 9531）、戦闘手帳的攻略回数。每项出错只记日志。
        first：这次是不是这个 section 第一次通关。旧 achv.on_dungeon_clear 按「dgn_cleared 里还没有」判断首通并自己加进去，
        这时新模块已经提交了，所以首通时先拿掉再交给它。"""
        import achv
        import battlestats
        import leveling
        import quests as Q
        state = self.state
        steps = [("分队经验", lambda: exp and (leveling.add_xp(self, exp), leveling.push_update(self))),
                 ("日間探索", lambda: achv.on_daily(self, "d_explore")),
                 ("通关成就", lambda: achv.on_dungeon_clear(self, instance, section)),
                 ("戦闘手帳", lambda: battlestats.dungeon_clear(self))]
        if first:
            state["dgn_cleared"] = [x for x in state.get("dgn_cleared") or () if int(x) != int(section)]
        for name, step in steps:
            try:
                step()
            except Exception:
                log.exception("地城通关的%s失败", name)
        if int(section) not in {int(x) for x in state.get("dgn_cleared") or ()}:
            state["dgn_cleared"] = sorted({*(int(x) for x in state.get("dgn_cleared") or ()), int(section)})
        Q.persist(self)

    def _shop_bought(self, items):
        """商店购买之后旧实现管的成就计数：日常「特販ショップで買い物」、新人訓練「工房でクオーツ 2 個を購入」（class 6 的物品件数）。"""
        import achv as A
        import quests as Q
        rows = self.design.table("item")
        try:
            A.on_daily(self, "d_shop")
            A.bump(self, "cum_shop_items", sum(items.values()))
            quartz = sum(n for iid, n in items.items() if (rows.get(iid) or {}).get("_class") == 6)
            if quartz:
                A.bump(self, "cum_shop_quartz", quartz)
        except Exception:
            log.exception("商店的成就计数失败")
        Q.persist(self)

    def _gacha_drawn(self, rolled):
        """抽卡之后旧实现管的计数：新人訓練「支援でキャラクターゲット」（抽到的角色数）、「ガチャでみっしぃ」、角色稀有度成就同步。抽卡教学看的也是这里。"""
        import achv as A
        import design as D
        import quests as Q
        try:
            A.bump(self, "cum_gacha_roles", len(rolled))
            mishi = sum(1 for rid in rolled if int(rid) in A._mishi_roles())
            if mishi:
                A.bump(self, "cum_gacha_mishi", mishi)
            A.sync_progress(self)
        except Exception:
            log.exception("抽卡的成就计数失败")
        Q.persist(self)
        self.story("happened", "event", "gacha")
        if self.gacha_timer:                         # 接着又抽了：从这一次重新算
            self.gacha_timer.cancel()
        self.gacha_timer = self.story_later(GACHA_DELAY)

    def _ap_bought(self):
        """BC 买 AP 之后旧实现管的成就计数：日常「APチャージ 1 回」（登录同步的 264 查询不算）。"""
        import achv as A
        import quests as Q
        try:
            A.on_daily(self, "d_ap")
        except Exception:
            log.exception("买 AP 的成就计数失败")
        Q.persist(self)

    def _achv_progress(self):
        """还没达成的成就的进度 {id: (当前, 需要)}（旧实现的计数）。"""
        import achv as A
        try:
            return {int(k): tuple(v) for k, v in A.progress_map(self).items()}
        except Exception:
            log.exception("成就进度算不出来")
            return {}

    def _achv_manual(self):
        import achv as A
        return set(A._manual_reward_ids())

    def _achv_claimed(self, results):
        """领奖之后旧实现管的连带：玩家经验、体力、「报酬可领取」通知移出、新角色的成就、存档。"""
        import achv as A
        import energy as E
        import leveling as LV
        import quests as Q
        for r in results:
            try:
                if r["level"]:
                    LV.grant(self, r["level"])
                if r["energy"]:
                    E.set_energy(self, r["energy"][0], E.get(self, r["energy"][0]) + r["energy"][1])
                A._remove_reward_notification(self, r["aid"])
            except Exception:
                log.exception("成就领奖的连带失败：%s", r["aid"])
        self._roles_got([rid for r in results for rid in r["new_roles"]])
        Q.persist(self)

    def _roles_got(self, rids):
        """新角色入账之后旧实现管的连带（旧 grant_role 做的）：成就计数。"""
        import achv
        import quests as Q
        for rid in rids:
            for hook in (lambda: achv.on_daily(self, "d_role_get"), lambda: achv.on_role_get(self, rid)):
                try:
                    hook()
                except Exception:
                    log.exception("发角色的成就计数失败")
        Q.persist(self)

    def _role_named(self, role_id, times):
        """指名召集做完后旧实现管的连带：成就（新人訓練「指名召集」累计、みっしぃ计数）和存档。"""
        import achv as A
        import quests as Q
        try:
            A.bump(self, "cum_gacha_named", times)
            if role_id in A._mishi_roles():
                A.bump(self, "cum_gacha_mishi", times)
            A.sync_progress(self)
        except Exception:
            log.exception("指名召集的成就计数失败")
        Q.persist(self)

    def _advanced(self, result):
        """觉醒做完后旧实现管的连带：新人訓練 48「キャラクター覚醒をする」要累计觉醒次数（成功才算），成就进度，存档。"""
        import achv as A
        import quests as Q
        try:
            if result["ok"]:
                A.bump(self, "cum_awaken", 1)
                if result["special"]:
                    A.bump(self, "cum_ultimate", 1)
            A.sync_progress(self)
        except Exception:
            log.exception("觉醒的成就计数失败")
        Q.persist(self)

    def _disbanded(self, result):
        """解雇做完后旧实现管的连带：成就进度和存档。"""
        import achv as A
        import quests as Q
        try:
            A.sync_progress(self)
        except Exception:
            log.exception("解雇的成就计数失败")
        Q.persist(self)

    def _push_star_plates(self):
        """星盘（メディカルクォーツ）没有自己的同步请求，旧实现在导力器同步之后推。"""
        import starplate as SP
        try:
            SP.push_all(self)
        except Exception:
            log.exception("星盘推送失败")

    def _achv(self, *calls):
        """成就 / 新人訓練的计数（还在旧实现）：9504 等「クオーツ強化」= cum_quartz，日間 9115 = d_quartz，
        9513「スロット解放」= cum_slot_open。"""
        import achv
        for fn, *args in calls:
            try:
                getattr(achv, fn)(self, *args)
            except Exception:
                log.exception("成就计数失败：%s %s", fn, args)

    def _team_power(self):
        import achv
        return achv._team_power(self)

    def _liberl_entered(self):
        import quests as Q
        self._achv(("on_move_continent",))
        Q.persist(self)

    def _guild_progress(self, level, techs, exp=0, tech_exp=0):
        """公会的成就：等级、几项技术到几级记历来最高的，投资的经验累加。没有变化就不动。"""
        import quests as Q
        saved = self.state.setdefault("achv_cum", {})
        best = {"cum_guild_lv": level, **{"cum_guild_tech%d" % lv: sum(t >= lv for t in techs) for lv in range(2, 6)}}
        more = {key: n - int(saved.get(key) or 0) for key, n in best.items() if n > int(saved.get(key) or 0)}
        more.update({key: n for key, n in (("cum_guild_exp", exp), ("cum_guild_tech_exp", tech_exp)) if n})
        if more:
            self._achv(*(("bump", key, n) for key, n in more.items()))
            Q.persist(self)

    def mira_spent(self, amount):
        import quests as Q
        self._achv(("bump", "cum_mira_spent", amount))
        Q.persist(self)

    def _airship_counts(self, counts):
        """飞行船做了什么（services/airship 的 counts）记进成就。"""
        import achv
        import quests as Q
        try:
            book = self.state.setdefault("achv_cum", {})
            for key, n in counts.items():
                if key == "rank":                                  # 9522「Rank3 を改装」：到过的最高等级
                    book["cum_cabin_rank3"] = max(int(book.get("cum_cabin_rank3") or 0), n)
                else:
                    book[key] = int(book.get(key) or 0) + n
            for _ in range(counts.get("cum_cabin_make", 0)):
                achv.on_daily(self, "d_airship")
            achv.sync_progress(self)
        except Exception:
            log.exception("飞行船的成就计数失败：%s", counts)
        Q.persist(self)

    def _expedition_done(self, levels):
        """遠征收取了：每日次数、升级的成就。levels：[(角色, 旧等级, 新等级)]。"""
        import achv
        import quests as Q
        try:
            achv.on_daily(self, "d_expedition")
            for rid, old, new in levels:
                if new > old:
                    achv.on_role_levelup(self, rid, new - old, new)
            achv.sync_progress(self)
        except Exception:
            log.exception("遠征的成就计数失败")
        Q.persist(self)

    def _ship_changed(self):
        """旧代码让船员下船之后重算飞行船给的上限，变了就推背包容量和角色同步。"""
        import handlers as H
        from .ids import C_BACKPACK
        from .net.frame import MSG_RPC
        from .net.rpc import Rpc, encode_rpcs
        from .services import bag
        from .services.airship_session import limits
        bonus, before = limits(self.design, self.state), self.state.get("ship_bonus") or {}
        if not bonus or bonus == before:
            return
        self.state["ship_bonus"] = bonus
        u32, u64, strs = bag.info_rpc(self.state, bag.equipped_slots(self.state.get("orbments")))
        self.out([(MSG_RPC, encode_rpcs([Rpc.make(C_BACKPACK, u32=u32, u64=u64, strs=strs)]))])
        if bonus["crew"] != before.get("crew", 0):
            H.push_role_sync(self)

    def _role_extra(self, rid, uid, data):
        """新模块拼好的 RoleData 上补旧实现管的字段：behavior（飞行船船员 / 编队状态），
        计算器「发送测试阵容」打开时的覆盖（等级、属性、满级战技；只改这次下发的数据）。"""
        import airship as AS
        import player_data as PD
        try:
            behavior = AS.behavior_info(self, uid, rid, "#" in uid)
        except Exception:
            log.exception("角色状态（behavior）拼不出来：%s", uid)
            behavior = None
        if behavior:
            data["behavior"] = behavior
        lineup = self.state.get("test_lineup") or {}
        if lineup.get("active") and str(rid) in (lineup.get("members") or {}):
            old = PD.role_def(rid, self, uid) or {}
            data.update({k: old[k] for k in ("level", "resume", "attribute", "crafts") if k in old})

    def _save_deployment(self, slots):
        """旧实现那一份阵形（战斗按它站位）。新人訓練「3人でチームを組む」在旧 266 处理器里保存阵形后判定，照旧。"""
        import achv
        import player_data as PD
        import quests as Q
        if PD.save_deployment(self, slots):
            Q.persist(self)
            try:
                achv.sync_tutorial(self)
            except Exception:
                log.exception("新人訓練判定失败")

    def _off_ship(self, uids):
        """飞行船船员下船（编成时把船员拖进队伍）。遠征中的不撤。"""
        import airship as AS
        import quests as Q
        busy = [u for u in uids if AS.is_expedition_member(self, u)]
        if busy:
            log.warning("遠征中的角色不能下船：%s", ", ".join(busy))
        drop = [u for u in uids if u not in busy]
        if drop:
            AS.drop_crew(self, drop)
            self._ship_changed()
            Q.persist(self)
            log.info("船员下船：%s", ", ".join(drop))

    def _fit_quartz(self):
        """给新角色装上自带的石英，推背包变化。"""
        import quests as Q
        from .ids import C_BACKPACK
        from .net.frame import MSG_RPC
        from .net.rpc import Rpc, encode_rpcs
        from .services import bag
        from .services.orbment import Orbments
        try:
            slots = Orbments(self.design).fit_defaults(self.state, bag.Rules(self.design))
        except Exception:
            log.exception("自带石英装不上")
            return
        if not slots:
            return
        self.state["_orbment_dirty"] = True
        equipped = bag.equipped_slots(self.state["orbments"])
        u32, u64, strs = bag.change_rpcs(self.state, bag.slot_changes(self.state, slots, equipped), equipped)
        self.out([(MSG_RPC, encode_rpcs([Rpc.make(C_BACKPACK, u32=u32, u64=u64, strs=strs)]))])
        Q.persist(self)

    def _orbment_resync(self):
        """角色有增减后要补发的导力器同步；没有就 None。拼不出来只记日志，不连累角色同步（旧处理器也是这样）。"""
        import handlers as H
        if not self.state.pop("_orbment_dirty", False):
            return None
        try:
            return H._orbment_payload(self)
        except Exception:
            log.exception("角色变化后补发导力器同步失败")
            return None

    def _save_team(self, raw):
        """把一套编成交给旧实现保存（旧 258 处理器做的事，不含应答）。收下了返回它存下的那套，否则 None。"""
        import achv
        import airship
        import player_data as PD
        import quests as Q
        if not raw:
            return None
        busy = airship.expedition_members_in_team(self, raw)
        if busy:
            GS.log("! [编队] %s 正在遠征，拒绝保存队伍" % ", ".join(busy))
            return None
        old = list(PD.deploy_ids(self)) + list(self.state.get("team_sub") or [])
        if not PD.save_team_order(self, raw):
            return None
        airship.on_team_changed(self, old)           # 编进队的飞行船船员撤下
        self._ship_changed()
        Q.persist(self)
        try:
            achv.sync_tutorial(self)                 # 新人訓練「3人でチームを組む」按人数补授
        except Exception:
            log.exception("编成保存后的新人訓練判定失败")
        return PD.team_order_json(self)

    def send(self, msg_type, body):
        with self._send_lock:                        # 旧代码的定时器线程也会推消息；Downstream 有状态（竞技场的围栏）
            self.out(self._down.feed(msg_type, body))

    def feed(self, mtype, body):
        forward = self._up.feed(mtype, body)
        replies, self._shared.replies = self._shared.replies, []
        self.out(replies)                            # 代答先发（和原来的代理一致），再交给旧实现
        for m, b in forward:
            self.handle(m, b)

    def before(self, rpcs):
        """每个上行消息处理之前 / 之后：存断线续玩要用的状态（legacy_resume）。出错只记日志。"""
        self._checkpoint(LR.before, rpcs)
        if self.logged_in and any(r.index == S_EXPLORATION and command(r) in ARRIVALS for r in rpcs):
            self.story_later()

    def after(self):
        self._checkpoint(LR.after)

    def _checkpoint(self, save, *args):
        if not self.logged_in:
            return
        try:
            save(self, *args)
        except Exception:
            log.exception("断线续玩的状态没存下")

    def after_login(self):
        """旧实现登录后对存档做的回填和自愈（属于还没重写的模块，随各模块迁走）。
        和旧 _after_login 一样逐项做，一项出错不影响别的。不做的：线上模式的几项（回收开局货币等），
        以及原作者自创的玩法（只做原版机制，2026-11-04 用户定）：开服新人礼包邮件（giftbox 990001，手游表里没有）、
        装备套装标签（随机词条体系）、男女主默认石英实物化。"""
        import battlestats as BS
        import player_data as PD
        import training as T
        self.logged_in = True
        self.resuming = RS.wanted(self.state, self.state.get(DG.RUN))
        for fix in (T.backfill_stars, BS.backfill, BS.migrate_book_ids, PD.heal_stale_role_state, PD.heal_role_ownership):
            try:
                fix(self)
            except Exception:
                log.exception("登录后存档自愈失败：%s", fix.__qualname__)

    def close(self):
        with GS.ACTIVE_LOCK:
            if self in GS.ACTIVE_CONNS:
                GS.ACTIVE_CONNS.remove(self)
