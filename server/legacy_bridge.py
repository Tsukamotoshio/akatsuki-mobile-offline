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
from collections import Counter

from .save import Store

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "legacy"))
import game_server as GS                                              # noqa: E402
from . import legacy_resume as LR                                     # noqa: E402
from . import rewrite as RW                                           # noqa: E402
from .core.dispatch import command                                   # noqa: E402
from .ids import C_ARENA, C_BATTLE, C_CONQUERING, S_EXPLORATION            # noqa: E402
from .proto import MODULES                                           # noqa: E402
from .services import level as LV                                      # noqa: E402
from .services.craft import apply_extra                               # noqa: E402
from .services import dungeon as DG                                   # noqa: E402
from .services import dungeon_battle as DB                             # noqa: E402
from .services import quest as QUEST                                  # noqa: E402
from .services import resume as RS                                    # noqa: E402
from .services import story as STORY                                  # noqa: E402
from .services import trigger as TR                                   # noqa: E402
from .services.battle import start as BS                              # noqa: E402
from .services.battle import state as ST                              # noqa: E402
from .services.battle.turn import END_BATTLE                          # noqa: E402
from .services.endless_tower import DAILY_KEY as TOWER_DAILY_KEY      # noqa: E402
from .modules import role as role_module                              # noqa: E402

log = logging.getLogger(__name__)
# 会话状态锁（离线只有一个玩家，一把就够）：请求处理（会话层）、旧代码的定时器回调、GM 命令排队执行，
# 不然定时器改存档时新模块的工作副本会把它覆盖掉（修改丢失），或者两边同时改同一个字典改出半截状态。
STATE_LOCK = threading.RLock()
LOGIN_FIXES = []                # 登录后额外要做的存档修正（install_* 按配置加进来；LegacyConn.after_login 依次执行）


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
    install_battle_start()
    install_retreat()
    install_endless_tower(design)
    install_level(design)
    install_challenge(design)
    install_kit_battles()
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
    install_open_battle()
    install_story()
    install_quest(design)
    if skip_tutorials:
        LegacyConn.skip_quests = frozenset(install_tutorial_skip(design))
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


def install_tutorial_skip(design):
    """跳过教学引导（配置 skip_tutorials，2026-11-04 用户要求先关掉）。
    手游的新手教学是一条链：9018 成就 → 9046 鉴定 → 9004 抽卡 → 9047 训练 → 9013 → 9010 编成 → 9035 新人訓練，
    另有 9050 → 9051、打开依頼面板时的 9021。每一环由服务器执行触发器接续（95461 等，客户端不发；手游表里有这一套，
    旧实现的 quests.TUTORIAL_CASCADE 就是它）。旧实现照 PC 流程推进，手游上引导会卡住：例如 9046 的鉴定引导指向快捷栏，
    而快捷栏启动时抛异常（训练活动数据）没建好，引导走不完、遮罩一直在。
    这里只管这条链上的任务（不是整个 quest type 32：那里面还有剧情子任务和章节标记，提前完成会坏剧情）：
      - 接取（start / start_tutorial_windowed）时先推 513（客户端 HasQuest 守卫，没接过就丢掉完成消息），紧接着照常
        complete（完成推送、解锁）；complete 后旧实现照常接续下一环，下一环一接又直接完成，整条链自动走完，
        后面依赖它的东西照常解锁（9013 → 编成按钮、9010 → 主线 160）；
      - 旧代码有两处不经过接取、直接把链上任务写成进行中（exam_flags_apply、tutorial_chain_heal，都在任务同步里跑）：
        跑完后把它们收掉；登录时（客户端同步之前）也收一次。这两种时机只改状态、不推包，接下来的同步会带上。
    第 5 组按原版做好教学后把配置改成 false 就恢复。"""
    import quests as Q
    triggers = design.table("trigger")
    chain = set(Q.TUTORIAL_CASCADE) | {triggers[t]["_aQuestId"] for ts in Q.TUTORIAL_CASCADE.values() for t in ts} | {9021}
    start, windowed, heal, exam = Q.start, Q.start_tutorial_windowed, Q.tutorial_chain_heal, Q.exam_flags_apply

    def start_or_finish(conn, qid):
        if int(qid) not in chain:
            return start(conn, qid)
        if Q.done(conn, qid):
            return False
        Q._push_quest(conn, 513, int(qid))
        return Q.complete(conn, int(qid))

    def windowed_or_finish(conn, qid, tag=""):
        return start_or_finish(conn, qid) if int(qid) in chain else windowed(conn, qid, tag)

    def finish_quietly(conn):
        """进行中的链上任务完成掉；上一环已完成、下一环还没接的（老存档、或以前关过接续）补接，接上即完成。不推包。"""
        if getattr(conn, "silent", False):           # 嵌套（complete → 任务同步 → 又走到这里）：外层已经在收
            return
        before = {qid for qid in chain if Q.done(conn, qid)}
        conn.push, conn.silent = lambda *a, **k: None, True
        try:
            for qid in sorted(chain):
                if Q.started(conn, qid):
                    Q.complete(conn, qid)            # complete 里会接续下一环
            for prev in Q.TUTORIAL_CASCADE:
                if Q.done(conn, prev):
                    Q.tutorial_cascade(conn, prev)
        finally:
            del conn.push, conn.silent               # 恢复类上的
        finished = sorted({qid for qid in chain if Q.done(conn, qid)} - before)
        if finished:
            log.info("跳过教学：完成教学任务 %s", finished)

    def heal_then_finish(conn):
        changed = heal(conn)
        finish_quietly(conn)
        return changed

    def exam_then_finish(conn, push=True):
        got = exam(conn, push=push)
        finish_quietly(conn)
        return got

    Q.start, Q.start_tutorial_windowed = start_or_finish, windowed_or_finish
    Q.tutorial_chain_heal, Q.exam_flags_apply = heal_then_finish, exam_then_finish
    LOGIN_FIXES.append(finish_quietly)
    return chain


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
    old_reward = RW.battle_reward
    RW.battle_reward = lambda conn: conn._battle_reward() if hasattr(conn, "fought") else old_reward(conn)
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
    要出角色而角色栏放不下、或角色旧实现还不支持的，那一叠也留着不扣）。
    发放走旧 grant_result（货币、物品已经是新实现；鉴定能直接出角色——188 种容器、みっしぃ推薦等——角色等第 3 组）。"""
    import items as IT
    import player_data as PD
    import rewards as RW
    from .modules import backpack as BP
    from .services.rewards import Rewards
    items, r = design.table("item"), Rewards(design.table("giftbox"), design.table("itemdrop"))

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
            # 出角色的：角色栏放不下，或旧实现的角色表里没有（手游独有的 75002–75008，入账了也同步不出来）→ 这一叠不鉴定、不扣
            if len(roles) > slots_left or any(PD.role_def(rid) is None for rid in roles):
                log.warning("鉴定：%d 要出角色 %s，角色栏不够（剩 %d）或角色未支持，保留", iid, roles, slots_left)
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
    from .services.achievement import POWER, WEEKLY_RAID, daily_ids, daily_progress, on_mobile, reward_of, weekly_raid_progress
    legacy_daily, progress = A.DAILY_ALL_IDS, A.progress_map

    def progress_map(conn):
        old = progress(conn)
        prog = on_mobile(design, {k: v for k, v in old.items() if k not in legacy_daily})
        prog.update(daily_progress(design, A._daily(conn).get("counts") or {}))
        prog.update(weekly_raid_progress(design, A._period(conn, "week").get("counts") or {}))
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


FLED = "battle_fled"        # 从重写的战斗撤退了，旧实现收尾之前记着


def install_battle_start():
    """旧实现开战记完账要推开场（battle.push_start_battle）：开场由重写的战斗推，这里只清上一场留下的。要装在各来源自己的 install_* 之前。"""
    import battle as B

    def push_start_battle(conn):
        # 放弃的训练关（退出 / 战败后没再打）留下的 quickbattle：别的战斗开场就清掉，免得它的胜利被当成那一关通关（见 install_training）。
        # 训练关自己开战前会先标一个 quickbattle_armed（training_run），这里认出来、保留。
        if not conn.state.pop("quickbattle_armed", False):
            conn.state.pop("quickbattle", None)
        for key in (BS.FIGHT, FLED, "battle_kills_counted"):
            conn.state.pop(key, None)

    B.push_start_battle = push_start_battle


def install_open_battle():
    """各来源开战还是调 battle.run_auto_battle，换成去开重写的战斗（modules/battle）；旧实现只留开战时的记账。要装在各来源自己的 install_* 之后。"""
    import battle as B

    def run_auto_battle(conn, mobs=None):
        if not (mobs or {}).get("source"):                # 旧实现的 GM 指令之类，没有编成
            log.warning("没有编成的战斗，不开：%s", mobs)
            return
        conn._open(mobs)

    LegacyConn.book_battle = staticmethod(B.run_auto_battle)
    B.run_auto_battle = run_auto_battle


def install_story():
    """剧情触发器开的战斗：编成在 rules/story_battles.json。"""
    import battle as B
    import event_dungeon as ED
    import quests as Q

    def start_trigger_battle(conn, mob_group, scene, trigger_id=0, count=None):
        if conn.state.get("in_battle"):                                                # 触发之后隔了 0.2 秒才到这里，可能已经开了
            return
        room = ED.sepith_battle_scene(conn.state.get("dungeon_instance"))              # セピス探索地里固定用那一层的背景
        row = conn.design.row("trigger", trigger_id) or {}                             # 旧实现给的敌人组和场景是 PC 表的，有几个和手游不一样
        spec = DB.story(conn.design, int(trigger_id), row.get("_aBattleMobGroup"), room or row.get("_aBattleScene") or B.BATTLE_SCENE_ID, DB.rules(DB.STORY))
        if not spec:
            log.warning("剧情战斗 %s 没有编成，不开", trigger_id)
            conn.state.pop("story_battle_trigger", None)                               # 旧实现靠它挡重复触发，留着就再也开不了
            return
        if conn.state.get("dungeon_floor_idx") is not None:
            conn.state["story_battle_in_dungeon"] = True                               # 结算时不推回城，客户端自己切回楼层
        B.run_auto_battle(conn, spec)

    def q151(conn):
        """任务 151 的手配魔獣：旧实现写死编成、直接推开场，这里按触发器开。返回 True 是这个事件处理了。"""
        if (Q._qstate(conn).get("151") or {}).get("check_fired") != 2 and not conn.state.get("story_battle_clearing"):       # 打赢过、正在收尾的不再开
            start_trigger_battle(conn, 0, 0, Q.Q151_BATTLE)
        return True

    B.start_trigger_battle, Q._q151_start_battle = start_trigger_battle, q151


def install_quest(design):
    """旧实现里改任务、执行触发器的地方（训练关、无限之塔、教学接续、战斗收尾）换成交给剧情引擎（services/story）。要装在 install_tutorial_skip 之前。"""
    import battle as B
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

    def killed(conn, roles):
        conn.story("killed", Counter(int(r) for r in roles))

    def won(conn, tid=0):
        if tid:
            conn.story("won", int(tid))

    Q.start, Q.complete, Q.on_enemy_killed, Q.after_story_battle = start, complete, killed, won
    Q.daily_quests_rollover = lambda conn: 0          # 换日由 modules/quest 管
    Q.set_step = lambda conn, qid, n: conn.story("force_step", int(qid), int(n))
    D.exec_trigger = D.fire_trigger = D.fire_scene = fire
    B._post_battle_delay = lambda tid: STORY_DELAY
    to_city = B._should_push_switchcity
    B._should_push_switchcity = lambda conn: not conn.state.get("battle_won") and to_city(conn)        # 序章打赢后接着播剧情，播完（任务 101 完成）才进城
    end, sync = B.push_end_reward, H.send_exploration_sync

    def push_end_reward(conn):
        out = end(conn)
        conn.story_later()
        return out

    B.push_end_reward = push_end_reward
    H.send_exploration_sync = lambda conn, quests=None: sync(conn, quests=conn.open_quests())       # 能接的和进行中的任务所在的城市要能去


def _send_to_city(conn):
    import battle as B
    B._send_back_to_city(conn)


STORY_DELAY = 1.5                                    # 秒。客户端收到战斗结算之后切回街区要一会儿，剧情晚一点发


def install_retreat():
    """重写的战斗里撤退：旧实现按败北收尾，只有这一处不一样。"""
    import battle as B
    restore = B._restore_after_loss

    def restore_after_loss(conn):
        """败北之后过 2.5 秒全队回满、清掉战斗的账。撤退的带着现在的血量接着走，只清账；这中间又开了一场的不能动它的账。"""
        fled = conn.state.pop(FLED, None)
        if conn.state.get("in_battle"):
            return
        if not fled:
            return restore(conn)
        for key in ("battle_lost", "battle_mobs"):
            conn.state.pop(key, None)

    end = B.push_end_reward

    def push_end_reward(conn):
        """输了不续战：客户端发 107 就是放弃，留着等续战的那一场不要了。"""
        if conn.state.get(BS.FIGHT) and not BS.running(conn.state):
            conn.state.pop(BS.FIGHT)
        return end(conn)

    B._restore_after_loss, B.push_end_reward = restore_after_loss, push_end_reward


def install_training(design):
    """旧实现的战斗训练胜利收尾（training.after_battle，匹配上进行中的那一关才有返回）之后：
    - 把这一关记进「已通关」（services/training_event）并落盘：客户端判没有任务的关卡是否通关、下一关的前置，都看同步里的 reward；
    - 没有任务的关，第一次通关发 _clearGift（クリア奖励）：有任务的关由任务的报酬触发器发，没有任务的没人发。_rushGift（每次通关的奖励）旧收尾本来就发。
    旧函数拿 quickbattle.trigger 去配刚打完的战斗的 trigger_id，没有触发器的关两边都是 0，任何没触发器的战斗都配得上
    （手游表里 3021 个战斗关没有触发器）；所以 push_start_battle 里别的战斗开场会清掉没被训练关标记过的 quickbattle（install_battle_start）。"""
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


TOWER_BATTLE, TOWER_PARTY, TOWER_ARMED = "tower_floor", "tower_party", "tower_armed"     # 不用 tower_battle：旧实现的结算（rewards.battle_reward）把它当 PC 版层号读


def install_endless_tower(design):
    """无限之塔开战由新模块做（modules/endless_tower → LegacyConn._tower_battle），这里改旧代码里和塔有关的三处：
    - 认塔的战斗（endless_tower.is_tower_trigger）：旧实现写死 PC 版的 200001–200200；改成手游表里 810 层的触发器。旧实现靠它在打完时
      不推回城、不走剧情收尾（客户端自己回街区、重开塔面板）。
    - 打赢的收尾（endless_tower.after_battle，旧实现胜利时调）：只认正在打的那一层（tower_battle）。第一次打过：这一层的任务完成
      （旧任务推 530 / 514；旧任务表是 PC 版的，奖励触发器查不到，所以不让它发）、发设计表里的初回奖励礼盒；每次都给三颗评价星
      和这一层的「無限の塔攻略」成就（有的话）。
    - 每次通关奖励（services/endless_tower 的说明）：旧实现胜利时先拼结算画面的奖励（battle.reward_json，在 after_battle 之前），
      在它第一次算这一场时发ミラ、掉落、分队经验，掉落并进「獲得物一覧」（items）。
    - 战斗队伍：客户端用这座塔的编成当战斗队伍（services/endless_tower 的说明），旧实现记账读的是主编成（player_starter_roles / bench_roles /
      站位 _ally_battle_slots）。塔开战时放一份 tower_party，这三个函数先看它；结算（经验分给谁）也读这几个函数，所以打完不清，
      下一场不是塔开的战斗开场时清：run_auto_battle 看 tower_armed 标记（它在开场推送前就要排队伍）。"""
    import types
    import achv
    import battle as B
    import endless_tower as LT
    import leveling
    import quests as Q
    import rewards as RW
    from .services import endless_tower as ET
    from .services.rewards import Rewards
    rewards = Rewards(design.table("giftbox"), design.table("itemdrop"))
    triggers = {r["_trigger"] for r in design.table("endless_tower").values()}

    def after_battle(conn, battle_tid):
        row = ET.by_trigger(design, int(battle_tid or 0))
        if not row or (conn.state.get(TOWER_BATTLE) or {}).get("tower") != row["_id"]:
            return
        conn.state.pop(TOWER_BATTLE)
        if not Q.done(conn, row["_quest"]):
            Q.start(conn, row["_quest"])
            Q.complete(conn, row["_quest"], run_reward=False)
            gift = ET.first_clear_gift(design, row)
            try:
                if gift:
                    RW.grant_result(conn, rewards.resolve(gift, force=1), tag="无限之塔第%s层初回" % row["_id"])
            except Exception:
                log.exception("无限之塔第 %s 层的初回奖励 %s 发放失败", row["_id"], gift)
        try:
            achv.grant(conn, ET.stars(row) + [a for a in [ET.clear_achievement(design, row)] if a])
        except Exception:
            log.exception("无限之塔第 %s 层的评价星发放失败", row["_id"])
        Q.persist(conn)
        log.info("无限之塔第 %s 层打赢", row["_id"])

    def clear_reward(conn, out):
        """这一场是正在打的塔层：发每次通关奖励，掉落并进结算画面的 items。"""
        row = ET.by_trigger(design, int((conn.state.get("battle_mobs") or {}).get("trigger_id") or 0))
        if not row or (conn.state.get(TOWER_BATTLE) or {}).get("tower") != row["_id"]:
            return
        got, exp = ET.clear_gift(rewards, row), ET.clear_exp(row)
        try:
            RW.grant_result(conn, {"currency": got["currency"], "items": got["items"], "roles": {}}, tag="无限之塔第%s层通关" % row["_id"])
            for iid, n in got["items"].items():
                out.setdefault("items", {})[str(iid)] = out["items"].get(str(iid), 0) + n
            if exp:
                leveling.add_xp(conn, exp)
                conn.state["player_level_push_pending"] = True                 # 等级推送等结算画面点完（push_end_reward）再补，旧实现的通用做法：结算时推会在击杀动画里弹升级横幅
        except Exception:
            log.exception("无限之塔第 %s 层的通关奖励发放失败", row["_id"])
        log.info("无限之塔第 %s 层通关奖励：货币 %s、物品 %s、分队经验 %s", row["_id"], got["currency"], got["items"], exp)

    def reward_json(conn, win):
        first = win and not conn.state.get("battle_rewarded")
        out = reward(conn, win)
        if first:
            clear_reward(conn, out)
        return out

    starters, bench, slots, run = B.player_starter_roles, B.bench_roles, B._ally_battle_slots, B.run_auto_battle
    reward = B.reward_json

    def party(conn):
        return conn.state.get(TOWER_PARTY) or (conn.state.get("battle_mobs") or {}).get("party") if conn is not None else None      # 試練の道的放在 spec 里

    def player_starter_roles(conn=None):
        p = party(conn)
        return list(p["starters"]) if p else starters(conn)

    def bench_roles(conn=None):
        p = party(conn)
        return list(p["subs"]) if p else bench(conn)

    def ally_battle_slots(conn):
        p = party(conn)
        return slots(types.SimpleNamespace(state={"deploy_slots": p["slots"]})) if p else slots(conn)

    def run_auto_battle(conn, mobs=None):
        if not conn.state.pop(TOWER_ARMED, False):
            conn.state.pop(TOWER_PARTY, None)
        return run(conn, mobs)

    LT.is_tower_trigger = lambda tid: int(tid or 0) in triggers
    LT.after_battle = after_battle
    B.player_starter_roles, B.bench_roles, B._ally_battle_slots = player_starter_roles, bench_roles, ally_battle_slots
    B.run_auto_battle = run_auto_battle
    B.reward_json = reward_json


KIT_BATTLE = "conquering_battle"                  # 正在打試練の道 / 武術大会：值是 spec 的 source。旧实现认这个标记，打完调 conquering.on_battle_end
RAID_HPS = "raid_hps"                             # 这一场レイドバトル敌方各只的开场血量


def install_challenge(design):
    """レイドバトル开战由新模块做（modules/challenge → LegacyConn._raid_battle），这里改旧代码里的两处：
    - 打完的收尾（challenge.on_battle_end，赢、输、撤退点完结算都调）：记伤害（敌方全体掉的血）、发参加赏、推 786（客户端重开面板）、记成就。
    - 中途断掉的一场留下的标记：下一场不是レイドバトル的战斗开场时清掉，免得被当成レイドバトル结算。
    在公会里打的另给ギルドポイント，重发成员名单（「ギルドメンバー」排行读成员的分数）。"""
    import achv
    import battle as B
    import challenge as LC
    import currency
    import items as IT
    import quests as Q
    from .core.clock import SystemClock, business_day
    from .ids import C_CHALLENGE
    from .modules import challenge as MC
    from .services import challenge as CH
    from .services import guild as G
    clock, push_start = SystemClock(), B.push_start_battle

    def clear_marks(conn):
        for key in ("challenge_battle", RAID_HPS):
            conn.state.pop(key, None)
        if conn.state.get("battle_type") == 2:                                 # 3 是别的玩法（Conquering）自己设的
            conn.state.pop("battle_type")

    def count(conn, damage):
        """成就计数：日間 / 週間在各自的计数里，永久的在 raid_all（旧成就表的 raid_*_all）。"""
        for period, mark in (("day", "d"), ("week", "w")):
            counts = achv._period(conn, period)["counts"]
            counts[mark + "_raid"] = int(counts.get(mark + "_raid") or 0) + 1
            counts[mark + "_raid_damage"] = int(counts.get(mark + "_raid_damage") or 0) + damage
        total = conn.state.setdefault("raid_all", {})
        total.update(total=int(total.get("total") or 0) + damage, battles=int(total.get("battles") or 0) + 1, best=max(int(total.get("best") or 0), damage))
        achv.sync_progress(conn)
        if not damage:
            achv.bump(conn, "cum_raid_zero")

    def on_battle_end(conn):
        damage = CH.damage_dealt(conn.state.get(RAID_HPS) or [], conn.state.get("mob_hp"))
        clear_marks(conn)
        now = clock.now()
        st = CH.settle(conn.state.get(CH.KEY), business_day(now), damage, bool(conn.state.get(G.KEY)))
        conn.state[CH.KEY] = st
        Q.persist(conn)
        got = []
        for iid, n in CH.fight_reward(design):
            try:
                IT.grant(conn, iid, n)
                got.append((iid, n))
            except Exception:
                log.exception("レイドバトル的参加赏 %s ×%s 发放失败", iid, n)
        try:
            count(conn, damage)
        except Exception:
            log.exception("レイドバトル的成就计数失败")
        Q.persist(conn)                                                        # 计数没有带来新成就时，achv 自己不落盘
        try:
            if conn.state.get(G.KEY):
                currency.grant(conn, G.POINTS, G.RAID_POINTS)
                Q.persist(conn)
                for index, u32, strs in G.member_rpcs(conn.state, now, achv._team_power(conn)):
                    conn.push(index, uint32=u32, strings=strs)
        except Exception:
            log.exception("レイドバトル的公会点数和成员名单失败")
        index, u32, s32, strs = MC.sync_rpc(st, now)
        conn.push(index, uint32=u32, sint32=s32, strings=strs)
        conn.push(C_CHALLENGE, uint32=[[MC.D["battle_end_reply"]]], sint32=[[]], strings=[[CH.items_json(got)]])
        log.info("レイドバトル打完：伤害 %s，今天累计 %s", damage, st["damage"])

    def push_start_battle(conn):
        if not (conn.state.get("battle_mobs") or {}).get("raid"):
            clear_marks(conn)
        return push_start(conn)

    B.push_start_battle = push_start_battle
    LC.on_battle_end = on_battle_end


def install_kit_battles():
    """試練の道、武術大会的战斗由新模块开（LegacyConn._kit_battle）、只归重写的战斗；旧代码里改三处：
    - 打完的收尾（conquering.on_battle_end）：推各自的结束消息，记账在分出胜负时已经做了（_kit_settle）。
    - 没有经验和掉落：奖励是 null，客户端不出结算画面。
    - 中途断掉的一场留下的标记，下一场别的战斗开场时清掉。"""
    import battle as B
    import conquering as LC
    reward, push_start = B.reward_json, B.push_start_battle

    def push_start_battle(conn):
        if conn.state.get(KIT_BATTLE) != (conn.state.get("battle_mobs") or {}).get("source"):
            conn.state.pop(KIT_BATTLE, None)
        return push_start(conn)

    LC.on_battle_end = lambda conn: conn._kit_end(conn.state.pop(KIT_BATTLE))
    B.reward_json = lambda conn, win: None if conn.state.get(KIT_BATTLE) else reward(conn, win)
    B.push_start_battle = push_start_battle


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
      发新角色时旧实现管的连带动作（男女主默认石英、等级同步、成就）还在这里调旧代码。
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

    def quiet(conn):
        return conn.silent                           # 跳过教学时的静默段（finish_quietly）：不推

    def send(conn, msgs):
        conn.out([(MSG_RPC, encode_rpcs([Rpc.make(index, u32=u32, strs=strs)])) for index, u32, strs in msgs])

    def push(conn):
        if quiet(conn):
            return
        teams, msgs = role.sync_messages(design, conn.state, conn.providers())
        if teams != conn.state.get("teams"):
            conn.state["teams"] = teams
            Q.persist(conn)
        send(conn, msgs)

    def push_update(conn, uids, source=role.NORMAL):
        msg = role.update_message(design, conn.state, uids, source, getattr(conn, "_role_extra", None))
        if msg and not quiet(conn):
            send(conn, [msg])
        return msg is not None

    def notify_full(conn):
        if not quiet(conn):
            send(conn, [role.full_message()])

    def grant_role(conn, role_id, join_team=False, push_level=True):
        rid = int(role_id)
        result = role.grant(conn.state, rid, story=join_team)
        if result == role.FULL:
            log.warning("角色栏已满（%d），不发角色 %d", role.capacity(conn.state), rid)
            PD.notify_role_full(conn)
        if result != role.NEW:
            return False
        if rid in PD.DEFAULT_SLOT_QUARTZ:            # 男女主设计自带的槽 1 石英补成真实物品
            try:
                PD.ensure_default_quartz(conn, [rid])
            except Exception:
                log.exception("默认石英补发失败：%d", rid)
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
    silent = False                                   # 只改状态、不推包（finish_quietly）
    quitting = False                                 # 強制終了了，客户端正在重启，旧实现的定时器也别再推
    book_battle = None                               # 旧实现开战时的记账（install_open_battle 设）
    store = None                                     # 登录的账号的 Store（会话层设）
    teller = None                                    # 会话层设的 fn(ask, *args)：剧情引擎做一件事
    skip_quests = frozenset()                        # 不做的教学任务，接到就完成（install_tutorial_skip）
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
            "craft_data": lambda: apply_extra(PD.craft_data(self), state),
            "capacity": capacity,
            "deployment": lambda: PD.deploy_slots(self),
            "team": lambda: PD.team_order_json(self),
            "save_team": self._save_team,
            "save_deployment": self._save_deployment,
            "off_ship": self._off_ship,
            "orbment_resync": self._orbment_resync,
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
            "dungeon_mirror": self._dungeon_mirror,
            "dungeon_battle": self._dungeon_battle,
            "battle_over": self._battle_over,
            "battle_count": self._battle_count,
            "battle_again": self._battle_again,
            "battle_quit": self._battle_quit,
            "tower_battle": self._tower_battle,
            "tower_challenged": lambda: self._achv(("on_daily", TOWER_DAILY_KEY),),
            "raid_battle": self._raid_battle,
            "kit_battle": self._kit_battle,
            "dungeon_cleared": self._dungeon_cleared,
            "advanced": self._advanced,
            "disbanded": self._disbanded,
            "after_sync": self._push_star_plates,
            "airship_counts": self._airship_counts,
            "expedition_done": self._expedition_done,
            "training_enter": self._training_enter,
            "training_tutorial": self._training_tutorial,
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
            if self.state.pop(KIT_BATTLE, None):
                self._kit_settle(self.state[BS.FIGHT])
            self._drop_battle()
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
        """剧情引擎做一件事。不推包的时候（finish_quietly）只改状态。"""
        return self.teller(ask, *args, tell=not self.silent)

    def story_later(self):
        """过一会儿看看有没有步骤的条件满足了（打够了魔兽、拿到了东西）：客户端回到街区以后才播得了剧情。"""
        def settle():
            busy = self.state.get("in_battle") or self.state.get(DG.RUN) or self.state.get("story_battle_clearing")
            if self in GS.ACTIVE_CONNS and self.store is not None and not self.quitting and not busy:       # 断线了的下次登录再说
                self.story("refresh")
        timer = threading.Timer(STORY_DELAY, settle)
        timer.daemon = True
        timer.start()

    def open_quests(self):
        """{任务: {"status", "pending_step"}}，能接的主线 / 支线 / 每日，和进行中的。"""
        view = STORY.View(self.state, lambda: 0, lambda qid: QUEST.closed(self.design, self.state, qid, time.time()))
        out = {k: q for k, q in (self.state.get("quests") or {}).items() if q.get("status") == QUEST.PENDING}
        for qid, row in self.design.table("quest").items():
            if row["_type"] in QUEST.BOARD and str(qid) not in (self.state.get("quests") or {}) and TR.quest_status(self.design, view, qid) == QUEST.STARTABLE:
                out[str(qid)] = {"status": QUEST.STARTABLE}
        return out

    def _quest_heal(self):
        """任务同步之前旧实现做的整理：教学接续（5d 迁走）。"""
        import quests as Q
        for fix in (lambda conn: Q.exam_flags_apply(conn, push=False), Q.tutorial_chain_heal, Q._heal_9016, Q._heal_9017):
            try:
                fix(self)
            except Exception:
                log.exception("任务同步前的整理出错")
        self._achv(("sync_level", True), ("sync_tutorial", True), ("sync_progress", True))

    def _quests_finished(self, qids):
        """任务完成之后旧实现管的连带：成就、扭蛋解锁、教学接续；任务变了，能去的城市也重算。"""
        import achv
        import handlers as H
        import quests as Q
        for qid in qids:
            hooks = [lambda: H.push_gacha_unlocks(self, qid), lambda: Q.tutorial_cascade(self, qid)]
            if self.design.row("quest", qid)["_type"] == QUEST.DAILY:
                hooks.append(lambda: achv.on_daily_quest(self))
            if qid in Q.QUEST_ACHV:
                hooks.append(lambda: achv.grant(self, [Q.QUEST_ACHV[qid]]))
            if qid == Q.Q101:                                             # 序章剧情播完：客户端没有可以回的场景，要送进城
                hooks.append(lambda: threading.Timer(STORY_DELAY, _send_to_city, (self,)).start())
            if qid == Q.Q102:
                hooks.append(lambda: Q.exam_flags_apply(self, push=True))
            if qid == 201:
                hooks.append(lambda: Q._heal_9016(self))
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
        self._exploration_sync()

    def _story_battle(self, tid):
        """剧情触发器开战：等客户端收到触发器应答、收掉剧情再开。"""
        import battle as B
        threading.Timer(0.2, lambda conn: B.start_trigger_battle(conn, 0, 0, tid), (self,)).start()

    def _player_exp(self, amount):
        import leveling
        leveling.add_xp(self, amount)
        leveling.push_update(self)

    def _event_shop(self, event):
        import shops
        return shops.event_shop_trigger(event)

    def _exploration_sync(self):
        import handlers as H
        H.send_exploration_sync(self)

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

    def _training_tutorial(self):
        """面板打开后战斗训练教学（9021 选关）的点火；幂等，条件没到自己跳过。"""
        import quests as Q
        Q.quickbattle_tutorial_open(self)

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
        import battle as B
        import design as D
        import quests as Q
        import training as T
        row = self.design.row("training_event", int(te))
        quest, trigger = int(row["_quest"]), int(row["_trigger"])
        if row["_type"] == 1:
            action = D.trigger(trigger) or {}
            group = int(action.get("_aBattleMobGroup") or 0) if trigger else int(row["_action"])
            first, *later = DB.waves(self.design, group, "stage-%d" % row["_id"], DB.rules(DB.STAGES), {}, action.get("_aBattleScene") or B.BATTLE_SCENE_ID)
            said = (self.design.row("text_jp", row["_newDesc"]) or {}).get("_text") or ""
            self.state["quickbattle_armed"] = True                          # 告诉 push_start_battle：这场是这一关自己的，别清 quickbattle
            try:
                B.run_auto_battle(self, {**first, "next": later, "trigger_id": trigger, "source": "training", **DB.stage_rules(said)})
            finally:
                self.state.pop("quickbattle_armed", None)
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
        """羁绊战力分要的最终能力值（旧实现的属性计算，取整）：{"hp", "str", "ats", "def", "adf", "spd"}；算不出给 None。"""
        import role_attrs as RA
        attrs = RA.player_attrs(self, int(rid), uid)
        if not attrs:
            return None
        return {"hp": attrs[2], "str": attrs[6], "def": attrs[7], "ats": attrs[8], "adf": attrs[9], "spd": attrs[10]}

    def _team_roles(self):
        """旧实现存着的那套编成的战斗用 RoleData 原型（player_data.battle_role_def，带战技列表；试練の道也拿它当战斗单位）：
        [[先发], [替补]]，空位和认不出的 uid 跳过。"""
        import player_data as PD
        index = PD.uid_index(self)
        rows = json.loads(PD.team_order_json(self))[:2]
        return [[d for d in (PD.battle_role_def(self, index[uid][0], uid) for uid in row if uid in index) if d] for row in rows]

    # 旧实现读的地城状态（战斗、物品进リュック都看它）。新的进出（modules/dungeon）每次变化都经 dungeon_mirror 同步过来。
    # 清理的键和旧实现离本（dungeon.push_exit）清的一致，另加 dungeon_section、dungeon_loot
    LEGACY_DUNGEON_KEYS = ("in_dungeon", "dungeon_instance", "dungeon_section", "dungeon_floor_idx", "dungeon_floor_key", "dungeon_floor_name",
                           "dungeon_floor_names", "dungeon_mob_uid", "dungeon_mob_floor", "dungeon_mob_done", "dungeon_cp", "simple_battle",
                           "used_interacts", "dead_mobs", "dyn_chest", "resume_state", "dungeon_loot", "dungeon_ko", "dungeon_continue", "dungeon_boss_turns")
    # 上一场战斗留下的账本：进本时清掉，不然没打第一场就断线会按它还原队伍的血量
    BATTLE_LEDGER_KEYS = ("role_hp", "role_hp_max", "role_ep", "cp", "battle_order_swap", "tower_party")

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
            for key in self.BATTLE_LEDGER_KEYS:
                state.pop(key, None)
            state["dungeon_loot"] = {"item": {}, "currency": {}, "role": {}}
        state.update(in_dungeon=True, dungeon_instance=run["instance"], dungeon_section=run["section"], dungeon_floor_idx=run["floor"],
                     dungeon_floor_names=list(run["floors"]), dungeon_floor_name=run["floors"][run["floor"]])

    def _dungeon_battle(self, uid, spec):
        """地城里碰到敌人：开战（打赢后旧实现推 514 把这只怪从地图上抹掉），返回 True。
        不开、返回 False 的：开场出错；正在打；这只怪这一层已经打死了（旧实现在结算时记进 dungeon_mob_done，514 要 1.5 秒后才推，
        客户端偶尔在这段时间对同一只怪再发一次交互——旧实现实机见过，再开就是白拿一场奖励），这时补推一次 514。"""
        import battle as B
        import dungeon as D
        state = self.state
        if state.get("in_battle"):
            return False
        floor = state.get("dungeon_floor_name")
        done = state.get("dungeon_mob_done")
        if isinstance(done, dict) and str(uid) in (done.get(floor) or []):
            D.push_remove_interact(self, uid, D.KIND_MOB)
            return False
        state.update(dungeon_mob_uid=uid, dungeon_mob_floor=floor, battle_won=False)
        B.run_auto_battle(self, spec)
        return bool(state.get("in_battle"))

    def _open(self, spec, side=None):
        """返回开成没有。没开成：别留在「战斗中」，不然以后都开不了战。"""
        try:
            opened = self.opener(spec, self._new_battle(spec, side))
        except Exception:
            log.exception("开战出错")
            opened = False
        if not opened:
            self._drop_battle()
        return opened

    def _drop_battle(self):
        """这一场不打了，开战时留的标记都去掉。"""
        for key in ("in_battle", "battle_mobs", "quickbattle", "story_battle_trigger", "story_battle_in_dungeon", KIT_BATTLE, BS.FIGHT):
            self.state.pop(key, None)

    def _new_battle(self, spec, side=None):
        """替重写的战斗开战：旧实现照旧记账。返回我方名单、每一战的站位和上一场打完的状态（只有地城里才接着上一场）。
        连续战旧实现只记一场，敌人是几战合起来的，打完最后一战一起发奖励。side：来源自己定好的我方，这里只补站位。"""
        import battle as B
        condition = LR.condition(self) if self.state.get("dungeon_instance") else {}        # 开战会清掉账本，先取
        waves = [spec, *spec.get("next", ())]
        self.book_battle(self, DB.whole(waves))
        members = [(rid, B._unit_uid(self, order)) for order, rid in enumerate(B.battle_order_roles(self))]
        first = len(B.player_starter_roles(self))
        booked, places = self.state["battle_mobs"], []
        for one in waves:                                                   # 站位按这一战的敌人排
            self.state["battle_mobs"] = one
            places.append(B.deployment_map(self))
        self.state["battle_mobs"] = booked
        return {"starters": members[:first], "bench": members[first:], "condition": condition, **(side or {}), "places": places}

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

    def _battle_again(self, times):
        """重写的战斗续战：收回败北时记的账。"""
        self.state.pop("battle_lost", None)
        self.state.update(in_battle=True, battle_continue_times=times)
        self.snapshot = True                                        # BC 已经扣了，这时断线也要能接着打
        if self.state.get("dungeon_instance"):
            self.state["dungeon_continue"] = 1

    def _battle_quit(self, battle):
        """強制終了：还在打的按败北收尾，但什么都不推，客户端马上重启。battle：还在打的，没有是 None。
        已经分出胜负、没等到 107 的只补上 107 的收尾。"""
        import battle as B
        self.quitting = True
        if battle:
            self._battle_over(battle)
        lost = self.state.get("battle_lost")
        if self.state.get("battle_mobs"):
            B.push_end_reward(self)
        if lost:                                                    # 旧实现过 2.5 秒才做，那时可能已经重新登录了
            self.state.pop(FLED, None)
            B._restore_after_loss(self)

    def _battle_over(self, battle):
        """重写的战斗分出了胜负：血量写回旧实现的账本（下一场、地城里回血都看它），由它发奖励、计数。
        返回 202 的字符串（要排在这一手的演出后面，由新战斗推）；别的它照常直接推。双方都还站着就是撤退了，旧实现按败北收尾。"""
        import battle as B
        everyone = [u for _, u in sorted(BS.members(battle).items())]
        winner = ST.winner(battle)
        win = winner == ST.PLAYER
        hps = [u["hp"] for u in everyone]
        self.state.update(role_hp=hps, role_hp_initial=hps, role_hp_max=[u["attrs"][ST.MAX_HP] for u in everyone], role_ep={i: u["ep"] for i, u in enumerate(everyone)},
                          cp={i: u["cp"] for i, u in enumerate(everyone)}, battle_boss_acts=battle["turns"],
                          mob_hp=[u["hp"] for u in battle["units"].values() if u["side"] == ST.ENEMY])      # レイドバトル按它算伤害
        if not win:
            self.state["battle_lost"] = True
        if not winner:
            self.state[FLED] = True
        if battle.get("ko") and self.state.get("dungeon_instance"):
            self.state["dungeon_ko"] = 1                            # 评价看
        if self.state.get(KIT_BATTLE):
            self._kit_settle(battle)
        self.fought = battle                                        # 结算（_battle_reward）看它
        end = []

        def push(index, uint32=None, uint64=None, sint32=None, strings=None):
            if index == C_BATTLE and uint32[0] == [END_BATTLE]:
                end.append(strings[0])
            else:
                LegacyConn.push(self, index, uint32=uint32, uint64=uint64, sint32=sint32, strings=strings)

        self.push = push
        try:
            B.push_end_battle(self, win)
        finally:
            del self.push, self.fought               # 回到类上的 push
        return end[0]

    def _battle_reward(self):
        """重写的战斗打赢了：发经验、货币（services/battle_reward），返回 202 的 Reward。"""
        import copy
        import random
        import achv
        import currency
        import handlers as H
        import quests as Q
        from .services.airship_session import battle_bonus
        from .services import battle_reward as BR
        from .services import guild
        from .services.battle import damage
        from .services.rewards import Rewards
        design, battle, state = self.design, self.fought, self.state
        lucky = sum(n for wave in battle["waves"] for _ in wave["roles"] for chance, n in guild.sepith(design, state.get(guild.KEY)) if random.random() * 100 < chance)      # 公会技术：每个敌人掷一次
        battle["sepith"] = battle.get("sepith", 0) + lucky
        exp, money = BR.earned(design, Rewards(design.table("giftbox"), design.table("itemdrop")), battle, damage.load()["gift_chance"], random)
        exp_pct, sepith_pct = battle_bonus(design, state)
        exp = exp * (100 + exp_pct) // 100
        money.update({t: n * (100 + sepith_pct) // 100 for t, n in money.items() if t in BR.SEPITH})
        work = {**state, "role_lv": copy.deepcopy(state.get("role_lv") or {})}
        levels = BR.level_up(design, work, battle, exp)
        out = BR.result_json(exp, money, levels)
        state["role_lv"] = work["role_lv"]
        state["battle_levelups"] = sum(new - old for *_, old, new in levels)      # 旧实现在 209 之后按它重推角色同步
        for t, n in money.items():
            currency.grant(self, t, n)                             # 连同地城「獲得物」和ミラ的成就
        for _, uid, rid, old, new in levels:
            if new > old:
                achv.on_role_levelup(self, rid, new - old, new)
                H.push_role_update_uid(self, uid)                  # 结算画面的属性增量 = 角色现在的数值 − 开战时的
        Q.persist(self)
        log.info("战斗奖励：经验 %d，货币 %s，升级 %s", exp, money, [(rid, old, new) for _, _, rid, old, new in levels if new > old])
        return out

    def _tower_battle(self, tower, quest, party, spec):
        """无限之塔开战（新模块已经扣了钥匙、回了 4097）：先接这一层的任务（客户端要先认识它，打赢后的完成推送才不会被丢；已完成的不重接），
        记下正在打哪一层、放好这座塔的战斗队伍（install_endless_tower），开战。"""
        import battle as B
        import quests as Q
        Q.start(self, quest)
        self.state.update({TOWER_BATTLE: {"tower": int(tower)}, TOWER_PARTY: party, TOWER_ARMED: True})
        B.run_auto_battle(self, spec)

    def _raid_battle(self, spec):
        """レイドバトル开战（新模块已经扣了次数）：记下开场血量（install_challenge 按它算伤害），开战。battle_type 2 让客户端显示分数。"""
        import battle as B
        self.state.update({"battle_type": 2, "challenge_battle": True, RAID_HPS: list(spec["hps"])})
        B.run_auto_battle(self, spec)

    def _kit_battle(self, spec, side):
        """試練の道、武術大会开战（新模块已经查过、备好双方）。旧实现记账时按 "party" 排人数和站位。
        武術大会开成了才扣次数或者 BC，马上存一份，这时断线也能接着打；没开成的推结束消息，客户端才离得开 VS 画面。"""
        import quests as Q
        from .services import arena as AR
        from .services import currency as CUR
        spec["party"] = {"starters": [rid for rid, _ in side["starters"]], "subs": [rid for rid, _ in side["bench"]], "slots": []}
        self.state.update({"battle_mobs": spec, KIT_BATTLE: spec["source"]})
        opened = self._open(spec, side)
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
        """抽卡之后旧实现管的计数：新人訓練「支援でキャラクターゲット」（抽到的角色数）、「ガチャでみっしぃ」、角色稀有度成就同步；
        抽卡教学 9017 还在进行中时补推 95172 / 95179（原版是客户端抽完后自己上报，老客户端不报会让引导遮罩挂死，旧实现实机考证）。"""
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
        try:
            quest = (self.state.get("quests") or {}).get("9017") or {}
            if int(quest.get("status") or 0) == 3:
                if int(quest.get("pending_step") or 0) == 1:
                    D.exec_trigger(self, 95172, fired_by="server")
                if int(((self.state.get("quests") or {}).get("9017") or {}).get("status") or 0) == 3:
                    D.exec_trigger(self, 95179, fired_by="server")
        except Exception:
            log.exception("抽卡教学 9017 补推失败")
        Q.persist(self)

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
        """领奖之后旧实现管的连带：玩家经验、体力、「报酬可领取」通知移出、新角色的默认石英 / 成就、存档。"""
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
        """新角色入账之后旧实现管的连带（旧 grant_role 做的）：男女主设计自带的槽 1 石英补成真实物品、成就计数。"""
        import achv
        import player_data as PD
        import quests as Q
        for rid in rids:
            if rid in PD.DEFAULT_SLOT_QUARTZ:
                try:
                    PD.ensure_default_quartz(self, [rid])
                except Exception:
                    log.exception("默认石英补发失败：%d", rid)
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
        for fix in (T.backfill_stars, BS.backfill, BS.migrate_book_ids, PD.heal_stale_role_state, PD.heal_role_ownership,
                    *LOGIN_FIXES):
            try:
                fix(self)
            except Exception:
                log.exception("登录后存档自愈失败：%s", fix.__qualname__)

    def close(self):
        with GS.ACTIVE_LOCK:
            if self in GS.ACTIVE_CONNS:
                GS.ACTIVE_CONNS.remove(self)
