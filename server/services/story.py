"""剧情引擎：任务和触发器合在一起跑。接取、报告、点光点、剧情播完发来的触发器、打赢战斗、打倒魔兽，都从这里进，
一次请求里能接着发生的事（步骤完成 → 检查触发器 → 下一步 → 子任务……）一直做到没有为止。

规则在 quest（状态机）、trigger（条件和动作）、story_link（剧情怎么接）；这里管执行顺序和动作的结果。改的是工作副本 s，抛 Refused 时调用方丢掉。
  - 触发器：先告诉客户端 [512] [1, 触发器]（它自己播剧情、开面板），再做状态动作。花费不够整个请求作废。
  - 客户端发来的触发器只在自己的条件满足时执行；条件不满足回 0，客户端自己会接着发 _triggerFailTriggerId（GlobalTriggerFailChecker）。
  - 剧情重复上报时任务可能已经走到后面了：「开始第 n 步」不会把任务往回拉。
  - 同一个检查触发器一次请求只执行一次。训练关的任务（_type 33）完成由关卡结算决定，不看检查触发器。
  - 剧情固定加入的角色不查角色栏；礼盒里的物品包满了也照给（任务奖励只有这一次机会，自定）。
  - 客户端能随便发、没有条件又给东西的触发器（剧情里送的物品，重播也会再发）只给一次，自定。
  - 新手教学（tutorial）：别的都做完之后看有没有该开、该完成的。skip：不做的教学，接到就当场完成。
"""
import json

from ..ids import C_BACKPACK, C_ENERGY, C_QUEST, C_TRIGGER
from ..proto import MODULES
from . import bag as B
from . import battle_flow as BF
from . import currency as CUR
from . import energy as EN
from . import level as LV
from . import quest as Q
from . import role_instances as RI
from . import story_link as SL
from . import trigger as TR
from . import tutorial as TU
from .mall import View as MallView
from .rewards import Rewards
from .role_sync import push as push_roles

GIVEN = "granted_giftbox_triggers"                          # 旧存档键，旧实现记的是 "触发器:礼盒"，这里记触发器号
KEYS = ("quests", GIVEN, *EN.KEYS, *RI.GRANT_KEYS)
READ = ("player_lv", "player_xp", "airship", "player_name")
PUSHED = "_story_pushed"                                    # 只在会话里，不进存档
TRIGGERED = MODULES["trigger"].down["Trigger"]
UPDATE_STEP = MODULES["quest"].down["UpdateStep"]
TRAINING = 33                                               # QuestType
FINISH, ACCEPT, STEP, DROP, SKIP = 1, 2, 3, 4, 5            # QuestTriggerAtype
PLAYER = 1                                                  # LevelType
BATTLE_DELAY = 0.2                                          # 秒：等客户端收到触发器应答、收掉剧情再开战
JOINS = 3                    # 触发器的 _aRoleType：3 的编进队伍（序章的クロエ）；0 和礼物盒里的（练级用的みっしぃ）只入库
GIFTS = ("currency", "energy", "item", "giftbox", "role", "level_xp")


class Refused(Exception):
    """做不了：条件不满足、花费不够。"""


class View(MallView):
    """触发器条件要看的玩家状态（trigger.py 开头的约定）。"""
    platform = 0

    def __init__(self, s, energy, closed=lambda qid: False):
        super().__init__(s)
        self._energy, self._closed = energy, closed

    def quest(self, qid):
        q = Q.get(self.s, qid)
        if not q:
            return None
        killed = (q.get("pending_step_data") or {}).get("killed_mobs") or {}
        return {"status": int(q["status"]), "completed_step": int(q.get("completed_step") or 0), "pending_step": int(q.get("pending_step") or 0),
                "killed_mobs": {int(k): int(v) for k, v in killed.items()}}

    def quest_closed(self, qid):
        return self._closed(qid)

    def energy(self):
        return self._energy()

    def level(self, ltype):
        return (int(self.s.get("player_lv") or 1), int(self.s.get("player_xp") or 0)) if ltype == PLAYER else None


class Story:
    def __init__(self, design, s, rewards, now, closed=lambda qid: False, skip=()):
        self.design, self.s, self.rewards, self.now, self.skip = design, s, rewards, now, skip
        self.ap = EN.Rules(design)
        self.view = View(s, lambda: EN.get(s, self.ap, EN.ACTION, now)[0], closed)
        self.out = []                                       # 要发的消息 (模块, u32, u64, s32, strs)，按顺序
        self.battle = 0                                     # 要开战的触发器
        self.exp = 0                                        # 分队经验
        self.new_roles, self.gave_roles = [], False
        self.finished = []                                  # 这次完成的任务
        self.checked = set()
        self.opened, self.seen = set(), []                  # 这次请求里开过的教学、教学要看的事
        self.shown = []                                     # 过一会儿自己收起的教学 [(教学, 几秒)]

    # ---- 入口
    def accept(self, qid):
        self._events(Q.start(self.design, self.s, qid, self.view))
        if self.design.row("quest", qid)["_type"] == Q.DAILY:
            self.seen.append(("event", "daily"))
        self._settle()

    def report(self, qid):
        self._finish(qid, Q.report(self.design, self.s, qid))
        self._settle()

    def abort(self, qid):
        if qid in TU.guides(self.design):                   # 放弃了马上又会开，练习用品会一直送
            raise Q.Refused(Q.ABORT_ERROR)
        self._events(Q.abort(self.s, qid))
        self._settle()

    def client_trigger(self, tid):
        """客户端发来的触发器。"""
        row = self.design.row("trigger", tid)
        if not row or not row["_clientTriggerable"] or not TR.check(self.design, tid, self.view):
            raise Refused("触发器 %s 的条件不满足" % tid)
        gifts = [1 if a[0] == "role" else a[-1] for a in TR.server_actions(self.design, tid) if a[0] in GIFTS]
        if gifts and min(gifts) > 0 and not TR.has_conditions(self.design, tid):        # 要花东西的（兑换）有花费挡着，不限次数
            given = self.s.setdefault(GIVEN, [])
            if any(str(g).split(":")[0] == str(tid) for g in given):                    # 旧实现记的是 "触发器:礼盒"
                return self.send(C_TRIGGER, [[TRIGGERED], [1, tid]])
            given.append(tid)
        self.seen.append(("trigger", tid))
        starts = TU.started_by(self.design, tid)
        if starts and not Q.get(self.s, starts):
            self._open(starts)
        else:
            self.fire(tid)
        again = TU.restart_trigger(self.design, tid)
        if again:
            self.fire(again)
        self._settle()

    def skip_tutorials(self, tids):
        """客户端的「Skip」：触发器 tids 说到的教学都做完。"""
        for qid in TU.named_by(self.design, tids):
            if not Q.get(self.s, qid):
                self._open(qid)                             # 还没轮到的也照开：要发的东西照发；客户端没接过的任务收到完成会丢掉
            self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))
            if TU.rules().get(qid, {}).get("again"):
                Q.set_taught(self.s, qid)
        self._settle()

    def happened(self, what, value):
        """教学要看的事（抽了卡、接了每日任务、探索完素材探索地）。只完成等着它的教学，下一个等客户端的画面走开了再开（refresh）。"""
        self.seen.append((what, value))
        self._tutorials(("finish",))

    def lesson(self, qid, done=False):
        """战斗里的教学：开、完成。战斗里播不了剧情，别的都不看。平时算做完的（again）第一次开时重新接。"""
        again = TU.rules().get(qid, {}).get("again")
        if again and not done and not (Q.get(self.s, qid) or {}).get("taught"):
            self._events(Q.reset(self.s, qid))
        if not Q.get(self.s, qid):
            self._open(qid)
        if done:
            self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))
        if again:
            Q.set_taught(self.s, qid)

    def tutorials(self):
        """登录时补上该开的教学（旧存档、换了设置）；开着却没法再练的、上次显示过的提示算做完，不然指引把界面盖住就出不来了。"""
        for qid, rule in TU.rules().items():
            if TU.running(self.s, qid) and ("show" in rule or rule.get("again") or "once" in rule and self.s.get(rule["once"]) or self._spent(qid) or self._missed(qid, rule)):
                self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))
        for qid in sorted(self.skip):                       # 换设置之前开着的
            if Q.get(self.s, qid):
                self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))
        self._tutorials()

    def hide(self, qid):
        """提示显示够了：还开着就收起。这时可能在地城或战斗里，别的事不在这里往下走。"""
        if TU.running(self.s, qid):
            self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))

    def click(self, qid):
        """点了任务的光点。返回有没有事发生。"""
        steps = SL.on_click(self.design, self.s, qid, self.view)
        if steps:
            self._pushed(qid)
        self._do(qid, steps)
        self._settle()
        return bool(steps)

    def refresh(self):
        """条件可能变了（拿到物品、回到街区）：该完成的步骤完成掉。"""
        self._settle()

    def won(self, tid):
        """打赢了触发器 tid 开的剧情战。"""
        steps = SL.on_win(self.design, self.s, tid, self.view)
        for qid, step in steps:
            self._do(qid, [step])
        self._settle()
        return bool(steps)

    def killed(self, mobs):
        """打倒的魔兽 {角色号: 只数}，记到正在数它们的步骤上。同一种魔兽在各地是不同的角色行（等级不同），模型和属性都一样的算同一种。
        只计数，够了的步骤等回到街区再完成（refresh）：地城和战斗里播不了剧情。"""
        kinds = {}
        for mob, count in mobs.items():
            kinds[self._kind(mob)] = kinds.get(self._kind(mob), 0) + count
        for key, q in (self.s.get("quests") or {}).items():
            n = q.get("pending_step") or 0
            tid = Q.check_trigger(self.design, int(key), n) if n and q["status"] == Q.PENDING else 0
            row = self.design.row("trigger", tid) if tid else None
            if not row or not row["_cQuestMobEnabled"]:
                continue
            wanted = [row["_cQuestMob%dId" % i] for i in (1, 2, 3) if row["_cQuestMob%dId" % i] > 0]
            hit = {mob: kinds[self._kind(mob)] for mob in wanted if self._kind(mob) in kinds}
            if hit:
                data = Q.count_kills(self.s, int(key), hit)
                self.send(C_QUEST, [[UPDATE_STEP], [int(key)]], strs=[[json.dumps(data, separators=(",", ":"))]])

    def _kind(self, rid):
        row = self.design.row("role", rid)
        return (row["_modelInfo"], row["_element"]) if row else rid

    def force_accept(self, qid):
        self._events(self._take(qid))
        self._settle()

    def force_finish(self, qid, reward=True):
        self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid), reward)
        self._settle()

    def server_trigger(self, tid):
        self.seen.append(("trigger", tid))
        self.fire(tid)
        self._settle()

    def force_step(self, qid, n):
        self._quest(STEP, qid, n)
        self._settle()

    # ---- 执行
    def send(self, index, u32=(), u64=(), s32=(), strs=()):
        self.out.append((index, u32, u64, s32, strs))

    def _events(self, events):
        for command, *args in events:
            self.send(C_QUEST, [[command], args], strs=[[]])

    def _take(self, qid):
        events = Q.start_by_trigger(self.design, self.s, qid)
        if events and qid in self.skip:
            self._events(events)
            self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))
            return []
        return events

    def _finish(self, qid, result, reward=True):
        events, tid = result
        if not events:
            return
        self._events(events)
        self.finished.append(qid)
        if reward and tid:
            self.fire(tid, tell=False)                      # 客户端报告时自己读奖励触发器弹出内容，不用告诉它

    def fire(self, tid, tell=True):
        """执行一个触发器，不查条件。"""
        if tell:
            self.send(C_TRIGGER, [[TRIGGERED], [1, tid]])
        for kind, *args in TR.server_actions(self.design, tid):
            if kind == "battle":
                self.battle = tid
            else:
                getattr(self, "_" + kind)(*args)
        for t in [] if self.battle == tid else SL.after(self.design, tid, self.view):
            self.fire(t)

    def _do(self, qid, steps):
        for what, value in steps:
            if what == "fire":
                self.fire(value)
            elif what == "start":
                self._events(Q.start_step(self.design, self.s, qid, value))
            elif what == "step":
                self._events(Q.complete_step(self.s, qid, value))
                self._check(Q.check_trigger(self.design, qid, value))
            elif what == "go on":
                self._do(value, SL.on_click(self.design, self.s, value, self.view))

    def _check(self, tid):
        if tid and tid not in self.checked:
            self.checked.add(tid)
            self.fire(tid)

    def _settle(self):
        while True:
            due = [d for d in Q.due_steps(self.design, self.s, self.view)
                   if d[2] not in self.checked and self.design.row("quest", d[0])["_type"] != TRAINING]
            if due:
                qid, n, tid = due[0]
                self._events(Q.complete_step(self.s, qid, n))
                self._check(tid)
                continue
            changes = [c for c in SL.child_changes(self.design, self.s, self.view) if c[0] != "go on" or not self._pushed(c[1])]
            for what, value in changes:
                if what == "accept":
                    self._events(Q.start_by_trigger(self.design, self.s, value))
                elif what == "drop":
                    self._events(Q.abort_by_trigger(self.s, value))
                else:
                    self._do(value, [(what, value)])
            if not changes and not self._tutorials():
                return

    def _pushed(self, qid):
        """任务 qid 的这一步推过没有，并记下。播剧情不改任务状态，不记住会一直播；只记在会话里，重新登录后没播完的会再播。"""
        q = Q.get(self.s, qid) or {}
        mark, known = [qid, q.get("completed_step"), q.get("pending_step")], self.s.get(PUSHED) or []
        if mark not in known:
            self.s[PUSHED] = [m for m in known if m[0] != qid] + [mark]
        return mark in known

    def _tutorials(self, only=("open", "mark", "finish")):
        """新手教学：该开的开、该完成的完成。返回有没有动。"""
        moved = False
        while found := TU.due(self.design, self.s, self.opened, self.seen, only, bool(self.skip)):
            moved, (what, qid) = True, found
            if what == "open":
                self._open(qid)
                continue
            if what == "mark":
                self._open(qid)                             # 没开过的也要送练习用品
            self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))
        return moved

    def _open(self, qid):
        """开一个教学，连同练习要用的东西。"""
        self.opened.add(qid)
        if "show" in TU.rules().get(qid, {}):
            self.shown.append((qid, TU.rules()[qid]["show"]))
        for tid in TU.opening(self.design, qid):
            self.fire(tid)

    def _missed(self, qid, rule):
        """还停在第一步，而开它的时候够的等级、材料现在不够了（9016 要用的材料先花掉了）。"""
        return int(Q.get(self.s, qid).get("completed_step") or 0) <= 1 and any(isinstance(need, dict) and not TU._done(self.design, self.s, need) for need in rule["after"])

    def _spent(self, qid):
        """开教学 qid 时送的练习用品有哪样不够了。"""
        gifts = []
        for kind, *args in (a for tid in TU.opening(self.design, qid) for a in TR.server_actions(self.design, tid)):
            if kind == "giftbox":
                got = self.rewards.resolve(args[0]) or {}
                gifts += [(what, *one) for what, key in (("currency", "currency"), ("item", "items"), ("role", "roles")) for one in (got.get(key) or {}).items()]
            elif kind in ("currency", "item", "role"):
                gifts.append((kind, *args[:2]))
        have = {"currency": lambda i: CUR.get(self.s, i), "item": lambda i: B.count(self.s, i), "role": lambda i: (self.s.get("roles_owned") or []).count(i)}
        return any(have[kind](i) < (1 if kind == "role" else n) for kind, i, n in gifts)

    # ---- 各种动作（trigger.SERVER_ACTIONS 的组）
    def _currency(self, kind, amount):
        if amount < 0:
            ok, updates = CUR.spend(self.s, [(kind, -amount)])
            if not ok:
                raise Refused("货币 %s 不够 %s" % (kind, -amount))
        else:
            updates = CUR.grant(self.s, kind, amount)[1]
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            self.send(index, u32, s32=s32, strs=strs)

    def _energy(self, amount):
        if amount < 0:
            if self.view.energy() < -amount:
                raise Refused("AP 不够 %s" % -amount)
            updates = EN.spend(self.s, self.ap, EN.ACTION, -amount, self.now)[1]
        else:
            updates = EN.grant(self.s, self.ap, EN.ACTION, amount, self.now)[1]
        for update in updates:
            self.send(C_ENERGY, [[EN.UPDATE], []], strs=[[update]])

    def _item(self, iid, amount):
        equipped = B.equipped_slots(self.s.get("orbments"))
        if amount < 0:
            ok, changes = B.take(self.s, iid, -amount, equipped)
            if not ok:
                raise Refused("物品 %s 不够 %s" % (iid, -amount))
        else:
            changes = B.grant(self.s, B.Rules(self.design), iid, amount, False, None, equipped)
        if changes:
            u32, u64, strs = B.change_rpcs(self.s, changes, equipped)
            self.send(C_BACKPACK, u32, u64, strs=strs)

    def _level_xp(self, kind, amount):
        if kind == PLAYER:
            self.exp += amount                              # 别的等级（游击士）表里只有 4 行，客户端没有显示的地方

    def _giftbox(self, gid):
        got = self.rewards.resolve(gid) or {}
        for kind, amount in (got.get("currency") or {}).items():
            self._currency(kind, amount)
        for iid, amount in (got.get("items") or {}).items():
            self._item(iid, amount)
        for rid, amount in (got.get("roles") or {}).items():
            self._role(rid, amount)

    def _role(self, rid, amount, kind=0):
        for _ in range(max(1, amount)):
            if RI.grant(self.s, rid, story=True, join=kind == JOINS) == RI.NEW:
                self.new_roles.append(rid)
            else:
                RI.add_dupes(self.s, rid)
            self.gave_roles = True

    def _quest(self, action, qid, n):
        if not self.design.row("quest", qid):
            return
        if action == ACCEPT:
            self._events(self._take(qid))
        elif action == STEP:
            q = Q.get(self.s, qid)
            if not q or (q.get("completed_step") or 0) < n:
                self._events(Q.start_step(self.design, self.s, qid, n))
        elif action == DROP:
            self._events(Q.abort_by_trigger(self.s, qid))
        elif action in (FINISH, SKIP):
            self._finish(qid, Q.complete_by_trigger(self.design, self.s, qid))


def play(ctx, ask, *args, tell=True):
    """在请求 ctx 里让剧情引擎做一件事（ask 是 Story 的方法名），成功就写回、排好要发的消息；抛 Refused 时 ctx 没动。
    tell：假的时候不发任务和触发器的消息（接下来有整份任务同步），送的东西照发。"""
    work, now = ctx.work((*KEYS, PUSHED), READ), ctx.clock.now().timestamp()
    story = Story(ctx.design, work, Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop")), now,
                  lambda qid: Q.closed(ctx.design, work, qid, now), ctx.design.skip_quests)
    result = getattr(story, ask)(*args)
    moved = work.get("quests") != ctx.state("quests")
    ctx.put_work(work)
    if story.gave_roles:
        push_roles(ctx)
    for index, u32, u64, s32, strs in story.out:
        if tell or index not in (C_QUEST, C_TRIGGER):
            ctx.send(index, u32=u32, u64=u64, s32=s32, strs=strs)
    LV.push(ctx, story.exp)
    if moved or story.exp:                                  # 升级后能接的任务也会变
        ctx.emit_each("quests_moved", finished=story.finished)
    for qid, seconds in story.shown:
        ctx.after(seconds, lambda later, qid=qid: later.emit_each("hint_over", qid=qid), key="hint %d" % qid)
    if story.battle:
        ctx.after(BATTLE_DELAY, lambda later: BF.open_story(later, story.battle))
    return result
