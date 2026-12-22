"""一回合：客户端的一条战斗请求 → 要回的消息。消息的种类和顺序见 docs/mobile/07 第 9 节「W0 结论」，回错一条客户端就停住。

做了开场、普攻、クラフト、アーツ的咏唱和发动、S クラフト、移动、待机、倒下、胜负。附加效果做了能力值增减和异常（status.py）。
"""
import json
import logging

from ..resume import spelling_info
from . import ai
from . import damage as D
from . import ground as G
from . import skill as K
from . import state as S
from . import status as ST
from . import timeline as T

START_BATTLE, END_BATTLE, ATTACK, SPELL, MOVE, WAIT, SBREAK, START_TURN, FLAGS, RETARGET, OPENING, ATTR = 201, 202, 203, 205, 206, 207, 210, 211, 213, 215, 218, 224
POLLING, END_TURN, SHOW_LOADING = 225, 226, 229
POLLING_END = 4
ROOM_MAKER = 1                                                     # 229：自己是房主，不是的话客户端当成旁观
MANUAL, HALF_AUTO, AUTO = 0, 1, 2                                  # BattleAiMode
FLOATING = 100000                                                  # 没有动作的技能，行动结束的跳字用它演
NO_BONUS = 2                                                       # at_bonus 表里没有效果的一格
BONUS_SLOTS = 4
log = logging.getLogger(__name__)


def dump(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def point(pos):
    return {"x": pos[0], "y": pos[1]}


def bonus(bid):
    return {"id": bid, "on_turn_start": False}


def updates(rows=None):
    return {"role_update": rows or {}, "role_update_by_status": {}}


def begin(send, payload):
    """开场：229 [房主]、201。201 不等客户端发 117：它续战过一次之后，下一场收到 229 不再发 117。"""
    send(SHOW_LOADING, [ROOM_MAKER], [])
    send(START_BATTLE, [], ["1"])                                  # 分片：先发片数
    send(START_BATTLE, [], [dump(payload)])


class Turn:
    """battle：services/battle/start.create 的结果，原地改。skill(id) → skill.load 的结果；send(命令, ints, strs)；
    settle(胜方) → 202 的字符串，在这一手的 226 之前调。"""

    def __init__(self, battle, skill, rules, rng, send, settle):
        self.battle, self.skill, self.rules, self.rng, self.send, self.settle = battle, skill, rules, rng, send, settle
        self.before = {o: (u["attrs"], ST.flags(u)) for o, u in battle["units"].items()}      # 客户端现在的能力值和标志
        self.notes, self.fresh = [], []                            # 这一手的状态池消息；这一手加上的状态

    # ---- 不占回合的 ----
    def opening(self):
        self.send(OPENING, [], [self._line()])

    def start(self):
        if not self.battle["ready"]:                               # 重复的 109 只回应答
            self.battle["turns"] += 1
            self.battle["ready"] = True
        self.send(START_TURN, [], ["[]"])

    # ---- 行动 ----
    def expects(self, order=None):
        """现在是不是在等行动（109 之后、还没行动过）；给了 order 还要轮到它。重复或迟到的请求照做会替下一个单位出手。"""
        return self.battle["ready"] and order in (None, S.current(self.battle)["order"])

    def attack(self, targets, sid, at):
        """客户端给的出手：普攻、クラフト、S クラフト，以及咏唱好的アーツ的发动（敌人的也由客户端发）。目标是客户端按范围算好的，at 是点的格子。"""
        me, units = S.current(self.battle), self.battle["units"]
        casting, me["spelling"] = me["spelling"], None
        skill = self.skill(casting["skill"] if casting else sid)
        to = me["pos"]                                             # 发动アーツ不走动
        if not casting:
            anchor = None if skill["on_map"] else self._aimed(me, skill, at)
            cells = G.body(anchor["pos"], anchor["size"]) if anchor else {tuple(at)}
            to, _ = G.stand(me, cells, ai.reach(me, skill), self._steps(me))
        self._strike(me, [units[o] for o in targets if o in units and K.allowed(me, units[o], skill["cast"])], skill, to, at)

    def spell(self, sid, at):
        """玩家开始咏唱。"""
        me, skill = S.current(self.battle), self.skill(sid)
        anchor = None if skill["on_map"] else self._aimed(me, skill, at)
        self._cast(me, skill, at, anchor["order"] if anchor else me["order"])

    def sbreak(self, order):
        """S ブレイク：插到队首，马上轮到。客户端随时能发（这一手行动前、两手之间），不影响 ready。"""
        unit = self.battle["units"].get(order)
        ok = bool(unit) and unit["side"] == S.PLAYER and unit["hp"] > 0 and unit["cp"] >= K.S_CRAFT_CP and not ST.has(unit, ST.NO_CRAFT, *ST.HELPLESS)
        if ok:
            unit["spelling"] = None                                # 客户端这时会收掉它的法术区域
            T.interrupt(self.battle["line"], order)
            self.battle["sbreak"] = order
        self.send(SBREAK, [int(ok)], [])

    def move(self, to):
        me = S.current(self.battle)
        to = tuple(to)
        self._walk(me, to if to in self._steps(me) else me["pos"])

    def wait(self):
        self.send(WAIT, [], [])
        self._finish(T.MOVE_TARRY, [])

    def act(self, mode=MANUAL):
        """替轮到的单位决定（ai.choose）。mode：我方的自动模式，敌人不看。"""
        me, units = S.current(self.battle), S.on_field(self.battle)
        if ST.has(me, *ST.FROZEN):
            return self.wait()
        skills = [self.skill(s) for s in me["skills"]] if me["side"] == S.ENEMY or mode == AUTO else []
        normal, steps, seen = self.skill(me["atk"]), self._steps(me), me
        if ST.has(me, ST.CHAOS):                                   # 混乱：在它眼里别人全是敌人，随便找一个普攻
            skills, seen = [], {**me, "side": S.ENEMY}
            units = [seen if u["order"] == me["order"] else {**u, "side": S.PLAYER} for u in units]
        plan = ai.choose(seen, units, skills, normal, steps, self.rules, self.rng)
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

    def _walk(self, me, to):
        me["pos"] = list(to)
        self.send(MOVE, [], [dump(point(to))])
        self._finish(T.MOVE_TARRY, [])

    def _cast(self, me, skill, at, target):
        """开始咏唱。EP 到发动时才扣：205 不带角色数据，而且被打断就不该花。"""
        aim = {"point": list(at)} if skill["on_map"] else {"target": target}
        me["spelling"] = {"skill": skill["_id"], **aim, "ally": not skill["cast"] & K.FOE, "fallen": bool(skill["select"] & K.TEAM_FALLEN)}
        self.send(SPELL, [me["order"]], [dump(spelling_info(me["spelling"]))])
        self._finish(skill["_spellDelay"], [])

    def _strike(self, me, targets, skill, to, at):
        me["pos"] = list(to)
        if K.usable(me, skill):
            key, amount = K.cost(me, skill)
        else:                                                      # 客户端自己会锁按钮；不扣也不生效，但 203 必须回
            log.warning("Order %d 付不起技能 %d，这一手落空", me["order"], skill["_id"])
            key, amount, targets = None, 0, []
        boost = self.rules["scraft_full"] if K.is_scraft(skill) and me["cp"] == S.MAX_CP else 1
        if key:
            S.change(me, **{key: -amount})
        paid = updates({str(me["order"]): {key: me[key]}} if key else None)
        shown = {str(u["order"]): self._hit(me, u, skill, boost) if u["side"] != me["side"] or ST.has(me, ST.CHAOS) else self._heal(me, u, skill) for u in targets}
        own = [c for add in skill["adds"] if skill["cast"] & K.FOE and add["case"] in ST.CHANGES and add["case"] not in ST.HARMFUL and any(x["is_hit"] for x in shown.values()) for c in self._attach(me, add)]
        gains = [x.pop("gain") for x in shown.values() if "gain" in x]
        if gains and not K.is_scraft(skill):
            S.change(me, cp=max(gains))
        self.send(ATTACK, [], [dump(point(to))])
        self._finish(skill["_delay"], [{
            "caster": [me["order"]], "skill": skill["_id"], "target": point(at), "is_opening": False, "is_main_skill": True,
            "total_damage": sum(x.get("diff_hp", 0) for x in shown.values()), "attackees_info": shown, "extra_status": {str(me["order"]): own} if own else {}, "cost_update": paid,
            "roles_data_update": updates({str(u["order"]): {k: u[k] for k in ("hp", "ep", "cp")} for u in (me, *targets)})}])

    def _hit(self, me, foe, skill, boost):
        """打一个敌人。打掉血的带 "gain"：双方各加多少 CP（受击方这里就加了）。"""
        if self.rng.random() * 100 >= ST.hit_rate(me, foe, skill, self.rules):
            return {"is_hit": False}
        if not skill["_power"]:
            return {"is_hit": True, **self._inflict(foe, skill)}
        critical = self.rng.random() * 100 < ST.critical_rate(me, foe, self.rules)
        amount = D.damage(me, foe, skill, self.rules, self.rng.uniform(-1, 1), critical, boost)
        gain = self.rules["cp_big" if amount * 100 >= foe["attrs"][S.MAX_HP] * self.rules["cp_big_share"] else "cp"]
        S.change(foe, hp=-amount, cp=gain)
        woken = self._note(foe, ST.remove(foe, lambda s: s["case"] == ST.SLEEP))
        side = D.affinity(me["element"], foe["element"])
        return {"is_hit": True, "show_hp_diff": True, "diff_hp": -amount, "is_critical": critical, "is_overcoming": side > 0, "is_resistant": side < 0, "gain": gain,
                **self._inflict(foe, skill, woken)}

    def _heal(self, me, ally, skill):
        """回复、强化一个自己人；倒下的要靠复活效果，这里不动。"""
        if ally["hp"] <= 0:
            return {"is_hit": True}
        shown = {"is_hit": True, "status": [c for add in skill["adds"] for c in self._attach(ally, add)]}
        if skill["_power"]:
            amount = D.heal(me, skill, self.rules)
            S.change(ally, hp=amount)
            shown.update(show_hp_diff=True, diff_hp=amount)
        return shown

    def _inflict(self, foe, skill, changes=()):
        """打中之后附加状态。changes：这一下已经引起的变化（打醒）。返回 attackees_info 里的字段。"""
        casting = foe["spelling"]
        changes = list(changes)
        for add in skill["adds"] if foe["hp"] > 0 else ():
            if add["case"] in ST.HARMFUL and ST.lands(add, foe, self.rules, self.rng.random() * 100):
                changes += self._attach(foe, add)
        return {"status": changes, **({"cancel_spell": True} if casting and not foe["spelling"] else {})}

    def _attach(self, unit, add):
        changes = ST.attach(unit, add)
        self.fresh += [s for what, s in changes if what == ST.ADDED]
        return self._note(unit, changes)

    def _note(self, unit, changes):
        """状态变化 → 演出里的 StatusData；状态池的消息先记着，225 之后发。"""
        for what, s in changes:
            text = dump({"uid": unit["uid"], "status": ST.shown(s)}) if what == ST.ADDED else unit["uid"]
            self.notes.append(({ST.ADDED: ST.APPEND, ST.REMOVED: ST.REMOVE, ST.UPDATED: ST.TICK}[what], [] if what == ST.ADDED else [s["id"]], [text]))
        return [{"status_change": what, "status": ST.shown(s)} for what, s in changes]

    def _tick(self, me):
        """自己的一手结束：毒、炎傷、凍結扣血，状态过一回合。返回 225 的 strs[1]。"""
        def info(shown, hp):
            return {"caster": [me["order"]], "skill": FLOATING, "target": point(me["pos"]), "is_opening": False, "is_main_skill": False, "total_damage": 0,
                    "attackees_info": shown, "extra_status": {}, "cost_update": updates(), "roles_data_update": updates(hp)}

        infos = []
        for loss in ST.losses(me, self.rules):
            S.change(me, hp=-loss)
            infos.append(info({str(me["order"]): {"is_hit": True, "show_hp_diff": True, "diff_hp": -loss}}, {str(me["order"]): {"hp": me["hp"]}}))
        changes = self._note(me, ST.tick(me, self.fresh))
        if changes:
            infos = infos or [info({}, {})]
            infos[-1]["extra_status"] = {str(me["order"]): changes}
        return infos

    def _sync(self):
        """能力值、标志变了的单位告诉客户端。行动后的延迟按这时的 SPD 算，客户端也是收到 226 才算。"""
        for order, u in self.battle["units"].items():
            attrs, flags = self.before[order]
            for attr in sorted({*attrs, *u["attrs"]}):             # 状态解除后，表里没有的属性从 attrs 里消失，要还原成默认值
                value = D.value(u["attrs"], attr)
                if value != D.value(attrs, attr):
                    self.send(ATTR, [order, attr, value], [])
                    if attr in (S.MAX_HP, S.MAX_EP):               # 上限变小会截掉现值；现值的编号在上限前一位
                        self.send(ATTR, [order, attr - 1, u["hp" if attr == S.MAX_HP else "ep"]], [])
            now = ST.flags(u)
            if now != flags:
                self.send(FLAGS, [order], [dump(now)])

    def _finish(self, tarry, attacks):
        """一手结束：演出、行动顺序、倒下的离场，分出胜负就结算，最后 226。"""
        battle = self.battle
        battle["ready"], battle["sbreak"] = False, None
        me, won = S.current(battle), S.winner(battle)
        ticks = [] if won else self._tick(me)
        for u in battle["units"].values():                         # 倒下的、打完的不留状态：客户端的状态池跨场保留
            if won or u["hp"] <= 0:
                self._note(u, ST.remove(u))
        self.send(POLLING, [POLLING_END], [dump(attacks), dump(ticks)])
        for note in self.notes:
            self.send(*note)
        self._sync()
        T.act(battle["line"], tarry, me["attrs"][S.SPD])
        for caster in S.retarget(battle, S.bury(battle)):
            self.send(RETARGET, [caster["order"]], [dump(spelling_info(caster["spelling"]))])
        battle["bonus"] = battle["bonus"][1:] + [NO_BONUS]
        if won:
            self.send(END_BATTLE, [], self.settle(won))
        self.send(END_TURN, [], [self._line(), dump(bonus(battle["bonus"][-1]))])

    def _line(self):
        return dump(T.payload(self.battle["line"]))
