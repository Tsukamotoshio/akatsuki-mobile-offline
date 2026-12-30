"""一回合：客户端的一条战斗请求 → 要回的消息。消息的种类和顺序见 docs/mobile/07 第 9 节「W0 结论」，回错一条客户端就停住。

做了开场、普攻、クラフト、アーツ的咏唱和发动、S クラフト、道具、移动、待机、撤退、倒下、胜负、续战。附加的状态在 status.py，它们对伤害、护盾、延迟的影响在 modifier.py，当场结算的效果在 effect.py。
"""
import json
import logging
from collections import Counter

from ..resume import spelling_info
from . import ai
from . import bonus as B
from . import damage as D
from . import effect as E
from . import final as F
from . import ground as G
from . import modifier as M
from . import passive as P
from . import skill as K
from . import state as S
from . import status as ST
from . import timeline as T
from . import trigger as Q
from .master import CRITICAL_RATE

START_BATTLE, END_BATTLE, ATTACK, SPELL, MOVE, WAIT, SBREAK, START_TURN, FLAGS, RETARGET, OPENING, SKILL_TARRY, SPELL_TARRY, ITEM_RANGE, ATTR = 201, 202, 203, 205, 206, 207, 210, 211, 213, 215, 218, 219, 220, 223, 224
POLLING, END_TURN, SHOW_LOADING, RETREAT, CONTINUE, RETREAT_RATE, SCORE = 225, 226, 229, 204, 212, 221, 227
POLLING_END = 4
ROOM_MAKER = 1                                                     # 229：自己是房主，不是的话客户端当成旁观
MANUAL, HALF_AUTO, AUTO = 0, 1, 2                                  # BattleAiMode
FLOATING = 100000                                                  # 没有动作的技能，行动结束的跳字用它演
AGAIN = 100001                                                     # 续战时把全队扶起来的那一招，客户端开战时总会预载
MAX_BOUNCES = 20                                                   # 双方都能反射、又不限次数时，弹这么多下就算了
log = logging.getLogger(__name__)


def dump(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def point(pos):
    return {"x": pos[0], "y": pos[1]}


def updates(rows=None):
    return {"role_update": rows or {}, "role_update_by_status": {}}


def differ(out, hp=0, ep=0, cp=0):
    """往 attackees_info 的一项里累加 HP / EP / CP 的跳字。"""
    for key, change in (("hp", hp), ("ep", ep), ("cp", cp)):
        if change:
            out["show_%s_diff" % key] = True
            out["diff_" + key] = out.get("diff_" + key, 0) + change


def differed(hp):
    out = {"is_hit": True}
    differ(out, hp)
    return out


def floating(unit, shown=None):
    """没有动作的一条演出：行动者自己的跳字、图标变化。血量给的是现在的。"""
    order = str(unit["order"])
    return {"caster": [unit["order"]], "skill": FLOATING, "target": point(unit["pos"]), "is_opening": False, "is_main_skill": False, "total_damage": 0,
            "attackees_info": {order: shown} if shown else {}, "extra_status": {}, "cost_update": updates(),
            "roles_data_update": updates({order: {k: unit[k] for k in ("hp", "ep", "cp")}} if shown else None)}


def begin(send, battle, payload):
    """开场：整个状态池、229 [房主]、201。201 不等客户端发 117：它续战过一次之后，下一场收到 229 不再发 117。"""
    for text in ("1", dump(ST.pools(battle["units"].values()))):   # 分片：先发片数
        send(ST.SYNC, [], [text])
    send(SHOW_LOADING, [ROOM_MAKER], [])
    send(START_BATTLE, [], ["1"])
    send(START_BATTLE, [], [dump(payload)])


class Turn:
    """battle：services/battle/start.create 的结果，原地改。skill(id) → skill.load 的结果；send(命令, ints, strs)；
    settle(胜方) → 202 的字符串，在这一手的 226 之前调。"""

    def __init__(self, battle, skill, rules, rng, send, settle):
        self.battle, self.skill, self.rules, self.rng, self.send, self.settle = battle, skill, rules, rng, send, settle
        self.before = {o: (u["attrs"], ST.flags(u), M.retreat(u)) for o, u in battle["units"].items()}      # 客户端现在的能力值和标志
        self.revived, self.delayed, self.floats = [], [], []       # 这一手扶起来的、推迟或提前的 Order；另外演的跳字 [(单位, attackees_info 的一项)]
        self.notes, self.fresh, self.given = [], [], []            # 这一手的状态池消息；这一手加上的状态，其中不是续期的
        self.tally = Counter()                                     # 这个请求里发生了几次，给手帳和成就：scraft、arts、sbreak、counter、dispel（打断敌人咏唱）、ko（自己人倒下）、kill
        self.seen = []                                             # 解析了哪些敌人（角色 id）
        self.slain = {}                                            # {倒下的 Order: 打倒他的人}
        self.expired = set()                                       # 这一手到期、收回的 (Order, 状态)
        self.combo = 0                                             # 这次触发的追加伤害打出了几下
        self.saved = {}                                            # 这一手靠「戦闘不能回避」撑住的 {Order: 用掉的那层}
        self.guards = {}                                           # 这一手挡住攻击的 {Order: (哪个护盾, 挡之前身上的状态)}
        self.gone = []                                             # 这一手没了的状态带着的「消滅/解除すると」[(单位, 状态, 触发)]
        self.aside = []                                            # 出手的人被反射时的状态变化
        self.begun = {o: {k: u[k] for k in ("hp", "ep", "cp")} for o, u in battle["units"].items()}      # 这一手开始时的
        self.shifts = {}                                           # 触发效果推迟（负数是提前）的格数 {Order: 格}

    # ---- 不占回合的 ----
    def opening(self):
        self.send(OPENING, [], [self._line()])

    def start(self, gifts=None):
        """gifts：教学补给各人的 {Order: {"cp" / "ep": 多少}}。"""
        infos = []
        if not self.battle["ready"]:                               # 重复的 109 只回应答
            self.battle["turns"] += 1
            self.battle["ready"] = True
            if self.battle["turns"] == 1:                          # 常驻加成：客户端开场时只有自己算的能力值
                self.before = {o: (u.get("table", u["raw"]), ST.NO_FLAGS, 0) for o, u in self.battle["units"].items()}
                self._sync()
                for order, u in self.battle["units"].items():
                    if more := u["traits"].get(M.ITEM_RANGE):
                        self.send(ITEM_RANGE, [order, more], [])
            self._rates()
            infos = [floating(unit, self._gift(unit, gift)) for unit, gift in ((self.battle["units"][o], gift) for o, gift in (gifts or {}).items())] + self._boon()
        self.send(START_TURN, [], [self._scenes(infos)])

    def _scenes(self, infos):
        """发给客户端的演出。显示分数的战斗里，客户端演完一条就把分数跳到它的 total_damage。"""
        if self.battle["info"]["type"] == S.SCORED:
            for info in infos:
                info["total_damage"] = S.score(self.battle)
        return dump(infos)

    @staticmethod
    def _gift(unit, gift):
        out = {"is_hit": True}
        differ(out, **S.change(unit, **gift))
        return out

    def _boon(self):
        """轮到时的 AT 奖励：回复。抢 S 插进来的人这一格就没有了。"""
        me, slots = S.current(self.battle), self.battle["bonus"]
        if slots[0]["case"] != B.HEAL:
            return []
        if B.wasted(me, slots[0]):
            slots[0] = B.EMPTY
            return []
        out, gained = B.gain(me, slots[0])
        differ(out, **gained)
        slots[0] = B.spent(me, slots[0])
        return [floating(me, out)]

    def _rates(self, but=None):
        """延迟率变了的告诉客户端。别人的在一手结束时发，客户端收尾时刷新招式，下一手的预览就对；行动者（but）的留到下一手开始，
        这一手的行动条客户端收到 226 才按手里的率算，不能先变。普攻的预览客户端从不刷新，显示的总是原来的延迟。"""
        for order, u in self.battle["units"].items():
            if order == but:
                continue
            old, u["rates"] = u["rates"], M.rates(u)
            for key in sorted({*old, *u["rates"]}):
                rate = u["rates"].get(key, 100)
                if rate != old.get(key, 100):
                    kind = M.CAST if key >= M.CAST else M.TARRY
                    self.send(SPELL_TARRY if kind == M.CAST else SKILL_TARRY, [order, key - kind, rate], [])

    # ---- 行动 ----
    def expects(self, order=None):
        """现在是不是在等行动（109 之后、还没行动过）；给了 order 还要轮到它。重复或迟到的请求照做会替下一个单位出手。"""
        return self.battle["ready"] and order in (None, S.current(self.battle)["order"])

    def attack(self, targets, sid, at):
        """客户端给的出手：普攻、クラフト、S クラフト，以及咏唱好的アーツ的发动（敌人的也由客户端发）。目标是客户端按范围算好的，at 是点的格子。"""
        me, units = S.current(self.battle), self.battle["units"]
        casting, me["spelling"] = me["spelling"], None
        skill = self.skill(casting["skill"] if casting else sid)
        to = me["pos"] if casting else self._approach(me, skill, at)      # 发动アーツ不走动
        self._strike(me, [units[o] for o in targets if o in units and K.allowed(me, units[o], skill["cast"])], skill, to, at, casting and casting.get("cost"))

    def use(self, targets, item, at):
        """用道具（skill.item），够不着就走过去。返回 (生效没有, 主石英有没有省下)：用不了、没有效果的不算生效。"""
        me, units = S.current(self.battle), self.battle["units"]
        done = self._strike(me, [units[o] for o in targets if o in units and K.allowed(me, units[o], item["cast"])], item, self._approach(me, item, at), at)
        kept = me["traits"].get(M.ITEM_KEPT, 0) if K.heals(item) else 0
        return done, bool(kept) and self.rng.random() * 100 < kept

    def spell(self, sid, at):
        """玩家开始咏唱。"""
        me, skill = S.current(self.battle), self.skill(sid)
        anchor = None if skill["on_map"] else self._aimed(me, skill, at)
        self._cast(me, skill, at, anchor["order"] if anchor else me["order"])

    def sbreak(self, order):
        """S ブレイク：插到队首，马上轮到。客户端随时能发（这一手行动前、两手之间），不影响 ready。"""
        unit = self.battle["units"].get(order)
        ok = bool(unit) and unit["side"] == S.PLAYER and unit["hp"] > 0 and unit["cp"] >= K.S_CRAFT_CP and not ST.has(unit, ST.NO_CRAFT, M.TAUNT, *ST.HELPLESS)
        if ok:
            unit["spelling"] = None                                # 客户端这时会收掉它的法术区域
            T.interrupt(self.battle["line"], order)
            self.tally["sbreak"] += self.battle.get("sbreak") != order         # 重复的只算一次
            self.battle["sbreak"] = order
        self.send(SBREAK, [int(ok)], [])

    def move(self, to):
        me = S.current(self.battle)
        to = tuple(to)
        self._walk(me, to if to in self._steps(me) else me["pos"])

    def wait(self):
        self.send(WAIT, [], [])
        self._finish(T.MOVE_TARRY, [])

    def retreat(self):
        """撤退：成功就结束这一场，失败花掉这一手。每个人带着的成功率另加。"""
        battle, base = self.battle, self.battle["info"]["retreat_rate"]
        away = bool(base) and self.rng.random() * 100 < base + M.retreat(S.current(battle))
        self.send(RETREAT, [int(away), base], [])
        if not away:
            return self._finish(T.MOVE_TARRY, [])
        battle["ready"] = False
        for u in battle["units"].values():
            self._note(u, ST.remove(u))
        for note in self.notes:
            self.send(*note)
        self.settle(None)                                          # 不发 202：客户端收到它会当成没撤退
        self.send(END_TURN, [], [self._line(), dump(B.payload(battle["bonus"][-1]))])

    def again(self):
        """续战：全倒的我方按「コンティニュー」那一招（全满，CP 到 100）起来，接着打。敌人的状态、咏唱不动。"""
        battle, skill = self.battle, self.skill(AGAIN)
        team = [u for u in battle["units"].values() if u["side"] == S.PLAYER]
        orders, revive = [u["order"] for u in team], next(a for a in skill["adds"] if a["case"] == E.REVIVE)
        for u in team:                                             # 先算站着，才补得上常驻加成；血量按补完的上限回
            u["hp"] = 1
        joined = P.rejoin(battle, self.skill, orders, set(), self.rules, self.rng)
        shown = {}
        for u in team:
            u.update(hp=0, cp=0)                                   # CP 是「变成 100」，不是加
            out = {"is_hit": True, "status": []}
            self._raise(u, revive, out)
            differ(out, **E.revive(u, revive))
            shown[str(u["order"])] = out
        battle["lost"], battle["again"] = False, battle.get("again", 0) + 1
        T.join(battle["line"], orders)
        scenes = [self._scene(team[0], skill, team[0]["pos"], team, shown, {}, updates(), True)]
        if joined:
            scenes.append({**floating(team[0]), "extra_status": {str(o): self._note(battle["units"][o], changes) for o, changes in joined.items()}})
        for note in self.notes:
            self.send(*note)
        self._sync()
        self._rates()
        self.send(CONTINUE, [battle["again"]], ["true", self._scenes(scenes), self._line()])

    def act(self, mode=MANUAL):
        """替轮到的单位决定（ai.choose）。mode：我方的自动模式，敌人不看。"""
        me, units = S.current(self.battle), S.on_field(self.battle)
        if ST.has(me, *ST.FROZEN):
            return self.wait()
        say, fits = F.plan(me)
        if say:
            return self._strike(me, [me], self.skill(say), me["pos"], me["pos"])
        skills = [self.skill(s) for s in me["skills"] if fits(s)] if me["side"] == S.ENEMY or mode == AUTO else []
        normal, steps, seen = self.skill(me["atk"]), self._steps(me), me
        if ST.has(me, ST.CHAOS):                                   # 混乱：在它眼里别人全是敌人，随便找一个普攻
            skills, seen = [], {**me, "side": S.ENEMY}
            units = [seen if u["order"] == me["order"] else {**u, "side": S.PLAYER} for u in units]
        rules = {**self.rules, "ai_skill": self.battle["ai_skill"]} if me["side"] == S.ENEMY and "ai_skill" in self.battle else self.rules
        if self.battle.get("no_revive"):
            units = [u for u in units if u["hp"] > 0]
        plan = ai.choose(seen, units, skills, normal, steps, rules, self.rng)
        if plan and ai.is_cast(plan["skill"]):
            return self._cast(me, plan["skill"], plan["at"], plan["anchor"])
        if plan:
            return self._strike(me, [self.battle["units"][o] for o in plan["targets"]], plan["skill"], plan["to"], plan["at"])
        to = ai.approach(seen, units, normal, steps)
        return self.wait() if to == tuple(me["pos"]) else self._walk(me, to)

    # ---- 共用 ----
    def _steps(self, me):
        return G.walkable(me, S.on_field(self.battle))

    def _aimed(self, me, skill, at):
        """点的格子上那个能选的单位。"""
        return next((u for u in S.on_field(self.battle) if K.allowed(me, u, skill["select"]) and tuple(at) in G.body(u["pos"], u["size"])), None)

    def _approach(self, me, skill, at):
        """走到哪一格出手。"""
        anchor = None if skill["on_map"] else self._aimed(me, skill, at)
        return G.stand(me, G.body(anchor["pos"], anchor["size"]) if anchor else {tuple(at)}, ai.reach(me, skill), self._steps(me))[0]

    def _walk(self, me, to):
        me["pos"] = list(to)
        self.send(MOVE, [], [dump(point(to))])
        self._finish(T.MOVE_TARRY, [])

    def _cast(self, me, skill, at, target):
        """开始咏唱。EP 到发动时才扣：205 不带角色数据，而且被打断就不该花。价钱按这时候的记下，咏唱当中消费率变了也不改（自定）。"""
        aim = {"point": list(at)} if skill["on_map"] else {"target": target}
        me["spelling"] = {"skill": skill["_id"], **aim, "ally": not skill["cast"] & K.FOE, "fallen": bool(skill["select"] & K.TEAM_FALLEN), "cost": K.cost(me, skill)[1]}
        self.send(SPELL, [me["order"]], [dump(spelling_info(me["spelling"]))])
        self._finish(M.cast_tarry(me, skill), [])

    def _strike(self, me, targets, skill, to, at, price=None):
        """price：咏唱开始时记下的价钱。返回这一手有没有生效，落空的是 False。"""
        me["pos"] = list(to)
        key, amount = K.cost(me, skill)
        if price is not None and key:
            amount, ready = price, me[key] >= price
        else:
            ready = K.usable(me, skill) and (Q.kind(skill) != Q.ITEM or bool(skill["adds"] and targets))
        if not ready:                                              # 客户端自己会锁按钮；不扣也不生效，但 203 必须回
            log.warning("Order %d 用不了技能 %d，这一手落空", me["order"], skill["_id"])
            key, amount, targets = None, 0, []
        boost = self.rules["scraft_full"] if K.is_scraft(skill) and me["cp"] == S.MAX_CP else 1
        if key:
            S.change(me, **{key: -amount})
        paid = updates({str(me["order"]): {key: me[key]}} if key else None)
        edge = {**self._edge(me, skill), "bonus": self.battle["bonus"][0]["case"]}
        shown, struck, extra = self._land(me, targets, skill, boost, edge, sure=Q.kind(skill) == Q.ITEM)
        if away := [u for u in targets if self._hostile(me, u) and not shown[str(u["order"])]["is_hit"]]:
            self._fire(me, Q.MISS, skill, away, extra=extra)
        if ready and me["side"] == S.PLAYER:
            self.tally["scraft"] += K.is_scraft(skill)
            self.tally["arts"] += Q.kind(skill) == K.ART
        if ready:
            self._fire(me, Q.USE, skill, [u for u in targets if self._hostile(me, u) and shown[str(u["order"])]["is_hit"]], extra=extra)
        if not edge.get(M.FIRM):
            self._knock(me, struck, skill, at, shown)
        self.send(ATTACK, [], [dump(point(to))])
        scene = self._scene(me, skill, at, targets, shown, extra, paid, True)      # 带着现值，要在反击之前拼
        counters = self._counter(me, [u for u in targets if not shown[str(u["order"])]["is_hit"]], scene["extra_status"])
        if self.battle.pop("last_blow", False):                    # 教学战：该练的都练了
            for foe in S.alive(self.battle, S.ENEMY):
                self.floats.append((foe, differed(S.change(foe, hp=-foe["hp"])["hp"])))
        self._finish(skill["_delay"] if Q.kind(skill) == Q.ITEM else M.tarry(me, skill), [scene, *counters], skill["shift"])
        return ready

    @staticmethod
    def _scene(me, skill, at, targets, shown, extra, paid, main):
        """225 里的一条演出。extra：{Order: 不在 shown 里的状态变化}。"""
        return {"caster": [me["order"]], "skill": skill["_id"], "target": point(at), "is_opening": False, "is_main_skill": main,
                "total_damage": sum(x.get("diff_hp", 0) for x in shown.values()), "attackees_info": shown, "extra_status": {str(o): changes for o, changes in extra.items() if changes}, "cost_update": paid,
                "roles_data_update": updates({str(u["order"]): {k: u[k] for k in ("hp", "ep", "cp")} for u in (me, *targets)})}

    def _edge(self, me, skill):
        """这一次出手的特性（STRIKE 的触发效果）：{哪种: 数字合计 或 贯穿哪些护盾}。自己这一手的出手另有 "bonus"：AT 奖励是哪种。"""
        out = {}
        for t in self._due(me, Q.STRIKE, skill):
            for _, add in t["gives"]:
                if add["case"] == M.PIERCING:
                    out[M.PIERCING] = [*out.get(M.PIERCING, ()), add]
                else:
                    out[add["case"]] = out.get(add["case"], 0) + add["params"][0]
        return out

    def _land(self, me, targets, skill, boost, edge, sure=False):
        """对每个目标生效，再算施放者自己的收获和触发效果。返回 (attackees_info, 打掉血的人, {Order: 另外的状态变化})。"""
        before, held = set(self.saved), {u["order"]: Q.of(u) for u in targets}      # 这一下才挂上去的，不算在挨打之前就有
        shown = {str(u["order"]): self._hit(me, u, skill, boost, edge, sure) if self._hostile(me, u) else self._heal(me, u, skill, edge) for u in targets}
        hit = [u for u in targets if self._hostile(me, u) and shown[str(u["order"])]["is_hit"]]
        struck = [u for u in hit if not shown[str(u["order"])].get("is_guard")]
        dealt = sum(x.pop("dealt", 0) for x in shown.values())
        gains = [x.pop("gain") for x in shown.values() if "gain" in x]
        own = self._use(me, M.of(me, M.INVISIBLE)) if hit else []                 # 打中了就现身
        if me["hp"] > 0:                                           # 可能被反射打倒
            if gains and not K.is_scraft(skill):
                S.change(me, cp=max(gains))
            own += self._profit(me, struck, skill, dealt, edge.get(M.LEECH, 0)) if struck else []
        if any(self._hostile(me, u) for u in targets):             # 「次の攻撃」的暴击率，打没打中都用掉
            own += self._use(me, [s for s in me["status"] if s["case"] == CRITICAL_RATE and s["cap"]])
        extra = {me["order"]: self.aside + own}
        self.aside.clear()
        if hit:
            self._fire(me, Q.HIT, skill, struck, shown, extra, blocked=[u for u in hit if u not in struck])
        if foiled := [u for u in hit if u not in struck]:
            self._fire(me, Q.FOILED, skill, foiled, extra=extra)
        if spared := [u for u in hit if u["order"] in self.saved.keys() - before]:
            self._fire(me, Q.SPARED, skill, spared, extra=extra)
        for foe in hit:
            if foe["hp"] <= 0:
                self.slain[foe["order"]] = me
                self._fire(me, Q.KILL, skill, extra=extra)
            elif skill["_power"] and foe["side"] != me["side"]:    # 混乱时自己人打的不算
                self._fire(foe, Q.HURT, skill, [me], extra=extra, guarded=foe not in struck, among=held[foe["order"]])
                if foe not in struck:
                    self._fire(foe, Q.GUARD, skill, [me], extra=extra, among=held[foe["order"]])
            if foe["order"] in self.saved.keys() - before:
                self._fire(foe, Q.SAVED, skill, [me], extra=extra, among=held[foe["order"]])
        if me["order"] in self.saved.keys() - before:              # 被反射打到撑住的
            self._fire(me, Q.SAVED, extra=extra)
        return shown, struck, extra

    def _counter(self, me, missed, extra):
        """躲开的人还手：打得着就用自己的反击技打一下，必中，不会再引来反击；封技时照样（自定）。extra：主演出的 extra_status，躲开得到的状态记在里面。返回演出。"""
        scenes = []
        for foe in missed:
            if foe["side"] == me["side"]:                          # 混乱的打自己人
                continue
            boon, last = {}, scenes[-1]["extra_status"] if scenes else extra
            self._fire(foe, Q.EVADE, foes=[me], extra=boon)
            skill = self.skill(foe["counter"]) if foe["counter"] and me["hp"] > 0 else None
            able = skill and G.stand(foe, G.body(me["pos"], me["size"]), ai.reach(foe, skill), {tuple(foe["pos"]): 0})[1]
            if able:
                self._fire(foe, Q.COUNTER, foes=[me], extra=boon)
            for order, changes in boon.items():
                last[str(order)] = last.get(str(order), []) + changes
            if able and me["hp"] > 0:
                shown, _, own = self._land(foe, [me], skill, 1, self._edge(foe, skill), sure=True)
                self.tally["counter"] += foe["side"] == S.PLAYER
                scenes.append(self._scene(foe, skill, me["pos"], [me], shown, own, updates(), False))
        return scenes

    def _fire(self, me, when, skill=None, foes=(), shown=None, extra=None, blocked=(), guarded=False, among=None):
        """me 的触发效果（trigger.py）。skill：这一手的招式；foes：打中的人，挨打、躲开时是打过来的人；blocked：用护盾挡住了的；among：只看这些触发，不给就是身上所有的。发动几次按出手算，不按人数。
        给 foes 的记进 shown（主演出的 attackees_info），别的状态变化记进 extra（{Order: 变化}），数字另外演跳字；没有演出可放的（不给 extra）都演跳字。"""
        units, floats = self.battle["units"], {}
        for t in self._due(me, when, skill, guarded or bool(blocked) and not foes, among):
            reach, done = [*foes, *(blocked if t["guarded"] else ())], False
            unlucky = {o for o in units if self.rng.random() * 100 >= t["each"]}
            t["on"], self.combo = when == Q.WHILE, 0
            for unit, add in ((u, add) for to, add in t["gives"] for u in self._reached(me, to, add, reach, t) if u["order"] not in unlucky):      # 边给边找：前面的打倒了人、扶起了人
                add = ST.stacked(unit, add)
                stays = add["case"] not in E.INSTANT and not add["cures"]
                if unit["hp"] <= 0 and add["case"] != E.REVIVE or stays and (ST.outranked(unit, add) or add.get("keep") and any(s["id"] == add["id"] for s in unit["status"])) or not self._lands(add, unit):
                    continue
                done, order = True, unit["order"]
                main = (shown or {}).get(str(order)) if any(unit is u for u in reach) else None
                out = main or floats.setdefault(order, {"is_hit": True, "status": []})
                if add.get("refill") and unit is me:
                    pool = self.guards[me["order"]][1] if (when == Q.GUARD or guarded) and me["order"] in self.guards else me["status"]
                    out["status"] += self._fresh(me, ST.refill(me, pool, t, add, me["order"]))
                else:
                    self._give(me, unit, add, out)
                if not main and extra is not None and order not in self.revived:      # 客户端在受击的一项里看到复活的状态才扶人，扶起来之前别的也不加
                    extra[order], out["status"] = extra.get(order, []) + out["status"], []
            t["times"] -= done and t["times"] > 0
            if not t["times"]:
                self._spend(me, t, extra)
        self.floats += [(units[o], out) for o, out in floats.items() if any(v for k, v in out.items() if k != "is_hit")]      # 满血回复那样没变化的不演

    def _spend(self, me, t, extra):
        """只带着触发的状态，触发都用完了就去掉。倒下的人 _finish 会一起清掉。"""
        if me["hp"] <= 0:
            return
        for s in [s for s in me["status"] if any(x is t for x in s.get("holds", ())) and not any(x["times"] for x in s["holds"]) and not any(x["bound"] == s["id"] for x in me["status"])]:
            changes = self._note(me, ST.remove(me, lambda x, s=s: x is s))
            if extra is None:
                self.floats.append((me, {"is_hit": True, "status": changes}))
            else:
                extra[me["order"]] = extra.get(me["order"], []) + changes

    def _due(self, me, when, skill=None, guarded=False, among=None):
        """me 现在发动的触发效果。WHILE 的满足了一次，要等条件断过才再算。先列好再一个个发动：前面的刚给的状态不算；轮到时状态已经没了的不发动（跟着护盾的除外：挡最后一下时已经没了）。"""
        now = {**me, **self.begun[me["order"]]}
        new = [t for s in self.given for t in s.get("holds", ()) if t["late"]]
        for t in [t for t in (Q.of(me) if among is None else among) if Q.ready(me, t, when, skill, guarded) and not t["on"] and Q.meets(now, t["settled"])
                  and not (t.get("src") and all(self.battle["units"][o]["hp"] <= 0 for o in t["src"])) and not any(t is x for x in new)]:
            used = self.saved.get(me["order"], {}) if when == Q.SAVED else self.guards.get(me["order"], [{}])[0] if when == Q.GUARD else {}
            if me["side"] == S.ENEMY and "last" in used and any("last" in add for _, add in t["gives"]) or t.get("mine") and Q.source(me, t) != me["order"]:      # 敌人用掉的已经是补的那层：不再补，免得打不完（自定）
                continue
            if self.rng.random() * 100 < t["chance"] and (when in (Q.GONE, Q.GUARD) or guarded or any(t is x for x in Q.of(me))):
                yield t

    def _reached(self, me, to, add, foes, trigger):
        """触发效果的一项给到谁。复活的给倒下了、已经离开行动顺序的自己人。"""
        if add["case"] == E.REVIVE:
            if self.battle.get("no_revive"):
                return []
            waiting = {o for o, _ in self.battle["line"]} | set(self.revived)
            return [u for o, u in self.battle["units"].items() if u["side"] == me["side"] == S.PLAYER and u["hp"] <= 0 and o not in waiting]
        if to == Q.GIVER:
            giver = self.battle["units"].get(Q.source(me, trigger))
            return [giver] if giver and giver["hp"] > 0 else []
        out, most = Q.targets(self.battle, me, to, foes), add["params"][5] if add["case"] == E.EXTRA else 0
        return sorted(self.rng.sample(out, most), key=lambda u: u["order"]) if 0 < most < len(out) else out

    def _lapse(self):
        """条件不满足了的 WHILE：下次可以再给，说好收回的收回；还满足、却被限时的顶替或解除掉的补上，有次数的不补。"""
        for me in self.battle["units"].values():
            for t in Q.of(me):
                if t["on"] and not Q.ready(me, t, Q.WHILE):
                    t["on"] = False
                    for unit in self.battle["units"].values() if t["lapse"] else ():
                        gone = ST.remove(unit, lambda s: s["src"] == me["order"] and any(s["id"] == add["id"] and s["params"] == add["params"] for _, add in t["gives"]))
                        if gone:
                            self.expired |= {(unit["order"], s["id"]) for _, s in gone}
                            self.floats.append((unit, {"is_hit": True, "status": self._note(unit, gone)}))
                elif t["on"] and t["lapse"]:
                    for unit, add in [(u, add) for to, add in t["gives"] if (add["case"] in ST.ATTACHED or "holds" in add) and not add["cap"] for u in Q.targets(self.battle, me, to)]:
                        if not any(s["id"] == add["id"] for s in unit["status"]) and self._lands(add, unit):
                            out = {"is_hit": True, "status": []}
                            self._give(me, unit, add, out)
                            self.floats.append((unit, out))

    def _give(self, me, unit, add, out):
        """触发效果的一项，记进 out（attackees_info 的一项）。"""
        if add["case"] == E.DEATH:
            self._hurt(unit, unit["hp"], out, back=False)
        elif add["case"] == E.LOSE_HP and unit["side"] == S.ENEMY and self.battle["info"]["type"] == S.SCORED:
            pass                                                   # 「レイドバトルに出現するボスには発動しません」
        elif add["case"] == E.LOSE_HP:
            loss = E.amount(unit, "hp", *add["params"][:2])
            self._hurt(unit, min(loss, unit["hp"] - 1) if unit["side"] == me["side"] else loss, out, back=False)      # 自己人的代价留 1
        elif add["case"] == E.EXTRA:
            self.combo = max(self.combo, self._extra(me, unit, add, out))
        elif add["case"] == E.STRIKE_CP:
            differ(out, cp=S.change(unit, cp=self.rules["cp"] * self.combo)["cp"])
        elif add["case"] == E.SEPITH:
            self.battle["sepith"] = self.battle.get("sepith", 0) + add["params"][0]
        elif add["case"] == E.RENEW:
            has = unit is me or any(s["id"] == add["of"] for s in unit["status"])
            out["status"] += self._fresh(unit, ST.renew(unit, add["of"], add["params"][0]) if has else ST.spread(me, unit, add["of"], add["params"][0]) if ST.passes(unit, {"id": add["of"], "case": ST.BASIC}) else [])
        elif add["case"] == E.DISPEL:
            out["status"] += self._note(unit, ST.remove(unit, lambda s: s["id"] == add["of"]))
        elif add["case"] == E.REVIVE:
            self._raise(unit, add, out)
            differ(out, **E.revive(unit, add))
        elif add["case"] in E.RESOURCES:
            differ(out, **E.resource(unit, add))
        elif add["case"] in E.DELAYS:
            self.shifts[unit["order"]] = self.shifts.get(unit["order"], 0) + add["params"][0] * (1 if add["case"] == E.GAIN_DELAY else -1)
        else:
            casting = unit["spelling"]
            out["status"] += self._attach(unit, add, me["order"])
            if casting and not unit["spelling"]:
                self._broken(me, unit, out)
        if unit["hp"] <= 0:
            self.slain.setdefault(unit["order"], me)

    def _extra(self, me, foe, add, out):
        """触发的追加伤害：必中、不暴击，有护盾就挡住、不算用掉一次（自定）；按能力值算的不看防御和减伤。返回打出几下。"""
        if self.battle["bonus"][0]["case"] == B.GUARD and me is S.current(self.battle) and self._hostile(me, foe):
            return 0
        attr, percent, hits, loss, element = add["params"][:5]
        if not ST.passes(me, {"id": 0, "case": E.EXTRA}) or not attr and not ST.passes(me, {"id": 0, "case": E.PLAIN_EXTRA}):
            return 0
        skill = self.skill(me["atk"])
        skill = {**skill, "_power": skill["_power"] * percent / 100, "_element": element or skill["_element"]}
        magic = attr not in (0, D.STR, D.DEF, D.AGL) or not attr and M.is_magic(skill)
        # 「連撃回数-2を無効」只挡减 2 下的，减几下记在 blocks 里状态编号的位置
        hits = max(0, hits - sum(less["params"][0] for t in self._due(me, Q.COMBO) for _, less in t["gives"] if ST.passes(me, {"id": less["params"][0], "case": M.FEWER})))
        for n in range(hits):
            if foe["hp"] <= 0 or M.shield(foe, magic):
                return n
            amount = E.fixed(me, {"params": [attr, percent]}) if attr else M.damage(me, foe, skill, self.rules, self.rng.uniform(-1, 1))
            self._hurt(foe, amount, out, magic=magic)
            differ(out, cp=S.change(foe, cp=-loss)["cp"])
        return hits

    @staticmethod
    def _hostile(me, unit):
        return unit["side"] != me["side"] or ST.has(me, ST.CHAOS)

    def _hit(self, me, foe, skill, boost, edge, sure=False):
        """打一个敌人。返回 attackees_info 里的一项；打掉血的带 "gain"：施放者加多少 CP（受击方这里就加了），和 "dealt"：实际打掉的血。"""
        if not sure and self.rng.random() * 100 >= ST.hit_rate(me, foe, skill, self.rules):
            return {"is_hit": False}
        out, amount = {"is_hit": True, "status": []}, 0
        if skill["_power"]:
            rate = ST.critical_rate(me, foe, self.rules) + (me["traits"].get(M.ARTS_CRITICAL, 0) if skill["_type"] == K.ART else 0)
            critical, side = self.rng.random() * 100 < rate or edge.get("bonus") == B.CRITICAL, D.affinity(me["element"], foe["element"])
            amount = M.damage(me, foe, skill, self.rules, self.rng.uniform(-1, 1), critical, boost, luck=self.rng.random() if me["traits"] else 0, ignore=edge.get(M.IGNORE, 0), extra=edge.get(M.MORE, 0))
            out.update(is_critical=critical, is_overcoming=side > 0, is_resistant=side < 0)
        amount += sum(E.fixed(me, add) for add in skill["adds"] if add["case"] == E.FIXED)
        if amount and edge.get("bonus") == B.GUARD:                # 对方的护盾不用掉
            return {**out, "is_guard": True}
        shield = M.shield(foe, M.is_magic(skill)) if amount else None
        if shield:                                                 # 出手的一方一手只用掉对方一次，弹回来的另算；贯穿的也用掉
            self.guards[foe["order"]] = shield, [*foe["status"]]
            out["status"] += self._use(foe, [shield])
            through = any(shield["case"] in p["cases"] and M.among(shield, p.get("domains")) for p in edge.get(M.PIERCING, ())) or self.rng.random() * 100 < M.piercing(me, skill)
            if not through or not ST.passes(me, {"id": 0, "case": M.PIERCE}):
                out["is_guard"] = True
                if M.reflects(shield):
                    self._reflect(me, foe, amount, out)
                return out
        if amount:
            out["gain"] = self.rules["cp_big" if amount * 100 >= foe["attrs"][S.MAX_HP] * self.rules["cp_big_share"] else "cp"]
            out["dealt"] = self._hurt(foe, amount, out, cp=out["gain"], magic=M.is_magic(skill))
            out["status"] += self._note(foe, ST.remove(foe, lambda s: s["case"] == ST.SLEEP))
            deaths = ["petrify_break"] * ST.has(foe, ST.PETRIFY) + [100] * (edge.get("bonus") == B.DEATH)
            if foe["hp"] > 0 and any(self._lands({"id": 0, "case": E.DEATH, "chance": chance, "bonus": 0}, foe) for chance in deaths):
                self._hurt(foe, foe["hp"], out, back=False)
        if foe["hp"] > 0:
            self._inflict(me, foe, skill, out)
        return out

    def _hurt(self, unit, amount, out, cp=0, back=True, magic=None):
        """掉血，记进 out。会倒下而有「戦闘不能回避」的留 1，同一手里再挨也一样、只用掉一次。back：挨打的一部分转成 HP；magic：魔法还是物理攻击，别的来源是 None。返回实际掉的血。"""
        fatal, order = amount >= unit["hp"], unit["order"]
        saved = [s for s in M.of(unit, M.UNDYING) if magic is None or s.get("beaten") != magic][:1] if fatal and order not in self.saved else []
        self.saved.update({order: s for s in saved})
        lost = -S.change(unit, hp=1 - unit["hp"] if fatal and order in self.saved else -amount, cp=cp)["hp"]
        differ(out, hp=-amount)
        out["status"] += self._use(unit, saved)
        if back and unit["hp"] > 0:
            differ(out, hp=S.change(unit, hp=M.converted(unit, M.HURT_TO_HP, amount))["hp"])
            out["status"] += self._use(unit, [s for s in M.of(unit, M.HURT_TO_HP) if s["cap"]])
        return lost

    def _reflect(self, me, foe, amount, out):
        """反射回去的按魔法伤害打给出手的人（自定），防御、暴击不再算；对方也能反射就再弹回来。
        出手的人的状态变化记进 self.aside，跟主演出走：跳字排在最后，这之后他又得到同一个状态的话先后就反了。"""
        outs = {me["order"]: {"is_hit": True, "status": self.aside}, foe["order"]: out}
        self.floats.append((me, outs[me["order"]]))
        for bounce in range(MAX_BOUNCES):
            hit = foe if bounce % 2 else me
            shown, shield = outs[hit["order"]], M.shield(hit, True)
            if not shield:
                shown["is_guard"] = False
                self._hurt(hit, amount, shown, magic=True)
                if hit["hp"] <= 0:
                    self.slain.setdefault(hit["order"], me if hit is foe else foe)
                return
            shown["is_guard"] = True
            shown["status"] += self._use(hit, [shield])
            if not M.reflects(shield):
                return

    def _lands(self, add, foe):
        return ST.lands(add, foe, self.rules, self.rng.random() * 100)

    def _inflict(self, me, foe, skill, out):
        """打中之后附加状态和效果，记进 out（attackees_info 里的一项）。"""
        casting = foe["spelling"]
        for add in skill["adds"]:
            case = add["case"]
            if case == E.OBSERVE:
                out["show_mob_info"] = True
                if foe["side"] == S.ENEMY:
                    self.seen.append(foe["role"])
            elif case in E.DELAYS and not out.get("is_delay"):
                self._delay(foe, out, skill, self._lands(add, foe))
            elif case == E.FIXED or not add["harmful"] or foe["hp"] <= 0 or not self._lands(add, foe):
                continue
            elif case == E.DEATH:
                self._hurt(foe, foe["hp"], out, back=False)
            elif case == E.LOSE_HP:
                self._hurt(foe, E.amount(foe, "hp", *add["params"][:2]), out, back=False)
            elif case in E.RESOURCES:
                differ(out, **E.resource(foe, add))
            else:
                out["status"] += self._attach(foe, add, me["order"])
        if casting and not foe["spelling"]:
            self._broken(me, foe, out)

    def _broken(self, me, unit, out):
        """me 打断了 unit 的咏唱。"""
        out["cancel_spell"] = True
        self.tally["dispel"] += (me["side"], unit["side"]) == (S.PLAYER, S.ENEMY)

    def _heal(self, me, ally, skill, edge):
        """回复、强化一个自己人。倒下的要有复活效果才起来，没有就不动。"""
        more = self.rules["critical"] if edge.get("bonus") == B.CRITICAL else 1
        if Q.kind(skill) == Q.ITEM:
            more *= 1 + me["traits"].get(M.ITEM_HEAL, 0) / 100
        out, revive = {"is_hit": True, "status": []}, next((a for a in skill["adds"] if a["case"] == E.REVIVE), None)
        if ally["hp"] <= 0:
            if not revive or self.battle.get("no_revive"):
                return out
            self._raise(ally, revive, out)
        if revive:
            differ(out, **E.revive(ally, B.raised(revive, more)))
        if skill["_power"]:
            differ(out, **S.change(ally, hp=int(M.heal(me, ally, skill, self.rules) * more)))
        for add in skill["adds"]:
            if add["case"] == E.GAIN_HP:
                add = B.raised(add, more)
            if add["case"] in E.RESOURCES:
                differ(out, **E.resource(ally, add, spare=True))
            elif add["case"] in E.DELAYS and not out.get("is_delay") and not (ally is me and edge.get(M.SLOW)):
                self._delay(ally, out, skill, self.rng.random() * 100 < ST.passes(ally, add))
            elif add["case"] not in E.INSTANT and (add["harmful"] or self._lands(add, ally)):
                out["status"] += self._attach(ally, add, me["order"])
        return out

    def _raise(self, unit, revive, out):
        self.revived.append(unit["order"])
        out["status"].append({"status_change": ST.ADDED, "status": ST.shown({**revive, "tick": 0, "used": 0})})      # 客户端看到它才把人扶起来；不进状态池

    def _delay(self, unit, out, skill, lands):
        if lands and skill["shift"]:
            out["is_delay"] = True
            self.delayed.append(unit["order"])

    def _profit(self, me, foes, skill, dealt, leech=0):
        """打人的招式给施放者自己的：增益状态、资源、吸收。返回状态变化；资源的变化用跳字演。"""
        changes, gains = [], E.drain(me, foes, skill["adds"], dealt)
        drain = me["traits"].get(M.DRAIN, 0) if skill["_type"] in (K.CRAFT, M.ATTACK) else 0
        drain += leech
        gains["hp"] += S.change(me, hp=M.converted(me, M.DAMAGE_TO_HP, dealt) + dealt * drain // 100)["hp"]
        for add in skill["adds"]:
            if add["case"] in E.GAINS:
                gains = {k: v + gains[k] for k, v in E.resource(me, add).items()}
            elif add["case"] not in E.INSTANT and not add["harmful"] and (add["case"] != M.PIERCE or add["params"][0] > 0) and self._lands(add, me):
                changes += self._attach(me, add, me["order"])
        if any(gains.values()):
            out = {"is_hit": True}
            differ(out, **gains)
            self.floats.append((me, out))
        return changes

    def _knock(self, me, struck, skill, at, shown):
        """击退、拉近。拉近从最近的开始挪，推开从最远的开始，免得互相挡。"""
        way, steps = skill["knock"]
        origin = me["pos"] if way == K.CASTER else at
        for foe in sorted((u for u in struck if u["hp"] > 0) if steps else (), key=lambda u: S.distance(u, {"pos": origin}), reverse=steps > 0):
            if way == K.RANDOM:
                origin = [foe["pos"][0] + self.rng.choice((-1, 1)), foe["pos"][1] + self.rng.choice((-1, 0, 1))]
            to = G.push(foe, S.on_field(self.battle), origin, steps)
            if to != tuple(foe["pos"]):
                foe["pos"] = list(to)
                shown[str(foe["order"])]["new_position"] = point(to)

    def _attach(self, unit, add, src):
        """回合数是负的贯穿只管那一招，不留在身上。"""
        changes = ST.attach(unit, add, src) if add["case"] != M.PIERCE or add["params"][0] >= 0 else []
        self.given += [s for what, s in changes if what == ST.ADDED]
        return self._fresh(unit, changes)

    def _fresh(self, unit, changes):
        self.fresh += [s for what, s in changes if what == ST.ADDED]
        return self._note(unit, changes)

    def _use(self, unit, statuses):
        return [shown for s in statuses for shown in self._note(unit, ST.use(unit, s))]

    def _note(self, unit, changes):
        """状态变化 → 演出里的 StatusData；状态池的消息先记着，225 之后发。"""
        self.gone += [(unit, s["id"], t) for what, s in changes if what == ST.REMOVED and unit["hp"] > 0 for t in s.get("holds", ()) if t["when"] == Q.GONE]
        for what, s in changes:
            text = dump({"uid": unit["uid"], "status": ST.shown(s)}) if what == ST.ADDED else unit["uid"]
            self.notes.append(({ST.ADDED: ST.APPEND, ST.REMOVED: ST.REMOVE, ST.UPDATED: ST.TICK, ST.USED: ST.USE}[what], [] if what == ST.ADDED else [s["id"]], [text]))
        return [{"status_change": ST.UPDATED if what == ST.USED else what, "status": ST.shown(s)} for what, s in changes]

    def _tick(self, me):
        """自己的一手结束：毒、炎傷、凍結扣血，状态过一回合。返回 225 的 strs[1]。"""
        infos = []
        for loss in ST.losses(me, self.rules):
            S.change(me, hp=-loss)
            infos.append(floating(me, differed(-loss)))
        for key, gain in ST.regens(me):
            gained, out = S.change(me, **{key: M.received(me, gain) if key == "hp" else gain}), {"is_hit": True}
            differ(out, **gained)
            infos += [floating(me, out)] if gained[key] else []
        gone = ST.tick(me, self.fresh)
        self.expired = {(me["order"], s["id"]) for what, s in gone if what == ST.REMOVED}
        changes = self._note(me, gone)
        if changes:
            infos = infos or [floating(me)]
            infos[-1]["extra_status"] = {str(me["order"]): changes}
        return infos

    def _sync(self):
        """能力值、标志变了的单位告诉客户端。行动后的延迟按这时的 SPD 算，客户端也是收到 226 才算。"""
        for order, u in self.battle["units"].items():
            attrs, flags, retreat = self.before[order]
            for attr in sorted({*attrs, *u["attrs"]}):             # 状态解除后，表里没有的属性从 attrs 里消失，要还原成默认值
                value = D.value(u["attrs"], attr)
                if value != D.value(attrs, attr):
                    self.send(ATTR, [order, attr, value], [])
                    if attr in (S.MAX_HP, S.MAX_EP):               # 上限变小会截掉现值；现值的编号在上限前一位
                        self.send(ATTR, [order, attr - 1, u["hp" if attr == S.MAX_HP else "ep"]], [])
            now = ST.flags(u)
            if now != flags:
                self.send(FLAGS, [order], [dump(now)])
            if M.retreat(u) != retreat:
                self.send(RETREAT_RATE, [order, M.retreat(u)], [])

    def _finish(self, tarry, attacks, shift=0):
        """shift：self.delayed 里的单位推迟几格。一手结束：演出、行动顺序、倒下的离场，分出胜负就结算，最后 226。"""
        battle = self.battle
        battle["ready"], battle["sbreak"] = False, None
        me = S.current(battle)
        done = S.winner(battle) == S.PLAYER                        # 打输了还可能续战，敌人的这一手照常收尾
        if not done and me["hp"] > 0:
            self._fire(me, Q.END, among=Q.held(me))                # 身上的状态带着的在过回合之前：最后一回合的也算
        ticks = [floating(u, out) for u, out in self.floats] + ([] if done or me["hp"] <= 0 else self._tick(me))      # 跳字带着现值，最后才拼
        self.floats = []
        if not done:
            self._fire(me, Q.END, among=me["triggers"])
            self._lapse()
            for u, t in [(u, t) for u, sid, t in self.gone if not any(s["id"] == sid for s in u["status"])]:      # 又得到一份的不算没了
                self._fire(u, Q.GONE, among=[t])
            for u in battle["units"].values():
                self._fire(u, Q.WHILE)
            fallen = []
            while down := [o for o, _ in battle["line"] if battle["units"][o]["hp"] <= 0 and o not in fallen]:      # 倒下的效果还会打倒人
                fallen.append(down[0])
                self._fire(battle["units"][down[0]], Q.FALL, foes=[self.slain[down[0]]] if down[0] in self.slain else ())
        won = S.winner(battle)                                     # 毒、触发效果也会打倒人
        me["acted"] += 1
        for u in battle["units"].values():                         # 倒下的、打完的不留状态：客户端的状态池跨场保留
            if won == S.PLAYER or u["hp"] <= 0:
                self._note(u, ST.remove(u))
        ticks += [floating(u, out) for u, out in self.floats]
        if glow := battle["bonus"][0].get("glow"):                 # 没出手的话客户端不会自己收
            ticks.append({**floating(battle["units"][glow[0]]), "extra_status": {str(glow[0]): glow[1:]}})
        joined = {} if won == S.PLAYER else P.rejoin(battle, self.skill, self.revived, self.expired, self.rules, self.rng)
        if joined:
            ticks.append({**floating(me), "extra_status": {str(o): self._note(battle["units"][o], changes) for o, changes in joined.items()}})
        for info in (*attacks, *ticks):                            # 客户端演到时才写这些现值，上限却先变了：这一手里没了的加成要算进去
            for o, now in info["roles_data_update"]["role_update"].items():
                now.update({key: min(now[key], battle["units"][int(o)]["attrs"][top]) for key, top in P.LIMITS})
        self.send(POLLING, [POLLING_END], [self._scenes(attacks), self._scenes(ticks)])
        if battle["info"]["type"] == S.SCORED:                                                 # 下一手开始时客户端用这个数重设分数
            self.send(SCORE, [S.score(battle)], [])
        for note in self.notes:
            self.send(*note)
        self._sync()
        self._rates(me["order"])
        for order in self.revived:
            T.revive(battle["line"], order, battle["units"][order]["attrs"][S.SPD])
        T.act(battle["line"], tarry if battle["bonus"][0]["case"] != B.RUSH else 0, me["attrs"][S.SPD], self.delayed, shift)
        for order, late in sorted(self.shifts.items()):            # 客户端不知道触发的提前和推迟，收到 226 会重建行动条
            T.push(battle["line"], [order], late)
        battle["ko"] = battle.get("ko", False) or any(u["side"] == S.PLAYER and u["hp"] <= 0 for u in battle["units"].values())
        cut = [u["order"] for u in battle["units"].values() if u["hp"] <= 0 and u["spelling"]]
        down = S.bury(battle)
        for order in down:
            self.tally["ko" if battle["units"][order]["side"] == S.PLAYER else "kill"] += 1
        for caster in S.retarget(battle, down):
            self.send(RETARGET, [caster["order"]], [dump(spelling_info(caster["spelling"]))])
        for order in cut:                                          # 倒下不会让客户端收掉法术区域，复活后会接着发动
            self.send(RETARGET, [order], [dump(None)])
        battle["bonus"] = battle["bonus"][1:] + [B.roll(battle["pool"], self.rng)]
        if won:
            self.send(END_BATTLE, [], self.settle(won))
        self.send(END_TURN, [], [self._line(), dump(B.payload(battle["bonus"][-1]))])

    def _line(self):
        return dump(T.payload(self.battle["line"]))
