"""一回合：客户端的一条战斗请求 → 要回的消息。消息的种类和顺序见 docs/mobile/07 第 9 节「W0 结论」，回错一条客户端就停住。

做了开场、普攻、クラフト、アーツ的咏唱和发动、S クラフト、移动、待机、倒下、胜负。技能的附加效果还没做，只算伤害和回复。
"""
import json
import logging

from ..resume import spelling_info
from . import ai
from . import damage as D
from . import ground as G
from . import skill as K
from . import state as S
from . import timeline as T

START_BATTLE, END_BATTLE, ATTACK, SPELL, MOVE, WAIT, SBREAK, START_TURN, RETARGET, OPENING = 201, 202, 203, 205, 206, 207, 210, 211, 215, 218
POLLING, END_TURN, SHOW_LOADING = 225, 226, 229
POLLING_END = 4
ROOM_MAKER = 1                                                     # 229：自己是房主，不是的话客户端当成旁观
MANUAL, HALF_AUTO, AUTO = 0, 1, 2                                  # BattleAiMode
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
        ok = bool(unit) and unit["side"] == S.PLAYER and unit["hp"] > 0 and unit["cp"] >= K.S_CRAFT_CP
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
        skills = [self.skill(s) for s in me["skills"]] if me["side"] == S.ENEMY or mode == AUTO else []
        normal, steps = self.skill(me["atk"]), self._steps(me)
        plan = ai.choose(me, units, skills, normal, steps, self.rules, self.rng)
        if plan and ai.is_cast(plan["skill"]):
            return self._cast(me, plan["skill"], plan["at"], plan["anchor"])
        if plan:
            return self._strike(me, [self.battle["units"][o] for o in plan["targets"]], plan["skill"], plan["to"], plan["at"])
        to = ai.approach(me, units, normal, steps)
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
        shown = {str(u["order"]): self._hit(me, u, skill, boost) if u["side"] != me["side"] else self._heal(me, u, skill) for u in targets}
        gains = [x.pop("gain") for x in shown.values() if "gain" in x]
        if gains and not K.is_scraft(skill):
            S.change(me, cp=max(gains))
        self.send(ATTACK, [], [dump(point(to))])
        self._finish(skill["_delay"], [{
            "caster": [me["order"]], "skill": skill["_id"], "target": point(at), "is_opening": False, "is_main_skill": True,
            "total_damage": sum(x.get("diff_hp", 0) for x in shown.values()), "attackees_info": shown, "extra_status": {}, "cost_update": paid,
            "roles_data_update": updates({str(u["order"]): {k: u[k] for k in ("hp", "ep", "cp")} for u in (me, *targets)})}])

    def _hit(self, me, foe, skill, boost):
        """打一个敌人。打掉血的带 "gain"：双方各加多少 CP（受击方这里就加了）。"""
        if self.rng.random() * 100 >= D.hit_rate(me, foe, skill, self.rules):
            return {"is_hit": False}
        if not skill["_power"]:
            return {"is_hit": True}
        critical = self.rng.random() * 100 < D.critical_rate(me, self.rules)
        amount = D.damage(me, foe, skill, self.rules, self.rng.uniform(-1, 1), critical, boost)
        gain = self.rules["cp_big" if amount * 100 >= foe["attrs"][S.MAX_HP] * self.rules["cp_big_share"] else "cp"]
        S.change(foe, hp=-amount, cp=gain)
        side = D.affinity(me["element"], foe["element"])
        return {"is_hit": True, "show_hp_diff": True, "diff_hp": -amount, "is_critical": critical, "is_overcoming": side > 0, "is_resistant": side < 0, "gain": gain}

    def _heal(self, me, ally, skill):
        """回复一个自己人；倒下的要靠复活效果，这里不动。"""
        if not skill["_power"] or ally["hp"] <= 0:
            return {"is_hit": True}
        amount = D.heal(me, skill, self.rules)
        S.change(ally, hp=amount)
        return {"is_hit": True, "show_hp_diff": True, "diff_hp": amount}

    def _finish(self, tarry, attacks):
        """一手结束：演出、行动顺序、倒下的离场，分出胜负就结算，最后 226。"""
        battle = self.battle
        battle["ready"], battle["sbreak"] = False, None
        self.send(POLLING, [POLLING_END], [dump(attacks), "[]"])
        T.act(battle["line"], tarry, S.current(battle)["attrs"][S.SPD])
        for caster in S.retarget(battle, S.bury(battle)):
            self.send(RETARGET, [caster["order"]], [dump(spelling_info(caster["spelling"]))])
        battle["bonus"] = battle["bonus"][1:] + [NO_BONUS]
        won = S.winner(battle)
        if won:
            self.send(END_BATTLE, [], self.settle(won))
        self.send(END_TURN, [], [self._line(), dump(bonus(battle["bonus"][-1]))])

    def _line(self):
        return dump(T.payload(self.battle["line"]))
