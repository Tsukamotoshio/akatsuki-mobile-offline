"""一回合：客户端的一条战斗请求 → 要回的消息。消息的种类和顺序见 docs/mobile/07 第 9 节「W0 结论」，回错一条客户端就停住。

现在做了开场、普攻、移动、待机、倒下、胜负；技能只按技能行算伤害，消耗、附加效果和敌人放技能还没做。
"""
import json

from . import damage as D
from . import ground as G
from . import state as S
from . import timeline as T

START_BATTLE, END_BATTLE, ATTACK, MOVE, WAIT, START_TURN, OPENING, POLLING, END_TURN, SHOW_LOADING = 201, 202, 203, 206, 207, 211, 218, 225, 226, 229
POLLING_END = 4
ROOM_MAKER = 1                                                     # 229：自己是房主，不是的话客户端当成旁观
RNG = 14
NO_BONUS = 2                                                       # at_bonus 表里没有效果的一格
BONUS_SLOTS = 4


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
    """battle：services/battle/start.create 的结果，原地改。skill(id) → 技能行；send(命令, ints, strs)；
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
        """玩家出手：目标是客户端按范围选好的，at 是点的格子。"""
        me, units = S.current(self.battle), self.battle["units"]
        skill = self.skill(sid)
        foes = [units[o] for o in targets if o in units and units[o]["hp"] > 0 and units[o]["side"] != me["side"]]
        cells = G.body(foes[0]["pos"], foes[0]["size"]) if len(foes) == 1 else {tuple(at)}
        to, _ = G.stand(me, cells, self._reach(me, skill), self._steps(me))
        self._strike(me, foes, skill, to, at)

    def move(self, to):
        me = S.current(self.battle)
        to = tuple(to)
        self._walk(me, to if to in self._steps(me) else me["pos"])

    def wait(self):
        self.send(WAIT, [], [])
        self._finish(T.MOVE_TARRY, [])

    def act(self):
        """替轮到的单位决定（敌人、自动战斗）：打得着的敌人里最近的一个，都打不着就往最近的走。"""
        me = S.current(self.battle)
        foes = sorted(S.foes(self.battle, me), key=lambda u: (S.distance(me, u), u["order"]))
        skill, steps = self.skill(me["atk"]), self._steps(me)
        stands = [(foe, *G.stand(me, G.body(foe["pos"], foe["size"]), self._reach(me, skill), steps)) for foe in foes]
        for foe, to, hit in stands:
            if hit:
                return self._strike(me, [foe], skill, to, foe["pos"])
        to = stands[0][1]
        return self.wait() if to == tuple(me["pos"]) else self._walk(me, to)

    # ---- 共用 ----
    def _steps(self, me):
        return G.walkable(me, S.on_field(self.battle))

    @staticmethod
    def _reach(me, skill):
        return skill["_rng"] + (me["attrs"][RNG] if skill["_plusRoleRng"] else 0)

    def _walk(self, me, to):
        me["pos"] = list(to)
        self.send(MOVE, [], [dump(point(to))])
        self._finish(T.MOVE_TARRY, [])

    def _strike(self, me, foes, skill, to, at):
        me["pos"] = list(to)
        shown = {str(foe["order"]): self._hit(me, foe, skill) for foe in foes}
        self.send(ATTACK, [], [dump(point(to))])
        self._finish(skill["_delay"], [{
            "caster": [me["order"]], "skill": skill["_id"], "target": point(at), "is_opening": False, "is_main_skill": True,
            "total_damage": sum(x.get("diff_hp", 0) for x in shown.values()), "attackees_info": shown, "extra_status": {}, "cost_update": updates(),
            "roles_data_update": updates({str(foe["order"]): {"hp": foe["hp"]} for foe in foes})}])

    def _hit(self, me, foe, skill):
        if self.rng.random() * 100 >= D.hit_rate(me, foe, skill, self.rules):
            return {"is_hit": False}
        critical = self.rng.random() * 100 < D.critical_rate(me, self.rules)
        amount = D.damage(me, foe, skill, self.rules, self.rng.uniform(-1, 1), critical)
        S.change(foe, hp=-amount)
        side = D.affinity(me["element"], foe["element"])
        return {"is_hit": True, "show_hp_diff": True, "diff_hp": -amount, "is_critical": critical, "is_overcoming": side > 0, "is_resistant": side < 0}

    def _finish(self, tarry, attacks):
        """一手结束：演出、行动顺序、倒下的离场，分出胜负就结算，最后 226。"""
        battle = self.battle
        battle["ready"] = False
        self.send(POLLING, [POLLING_END], [dump(attacks), "[]"])
        T.act(battle["line"], tarry, S.current(battle)["attrs"][S.SPD])
        S.bury(battle)
        battle["bonus"] = battle["bonus"][1:] + [NO_BONUS]
        won = S.winner(battle)
        if won:
            self.send(END_BATTLE, [], self.settle(won))
        self.send(END_TURN, [], [self._line(), dump(bonus(battle["bonus"][-1]))])

    def _line(self):
        return dump(T.payload(self.battle["line"]))
