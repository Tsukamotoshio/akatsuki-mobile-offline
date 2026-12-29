"""战斗的行动顺序和状态（services/battle），以及客户端模型 battle_client 自己的检查。不依赖游戏数据。"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import timeline as T                   # noqa: E402
from server.tests.battle_client import Client, Hang                # noqa: E402

HIT, HEAL, BLAST, BIND, FIELD = 1, 2, 3, 4, 5                       # 普攻、辅助魔法、攻击魔法、延迟攻击、选格子的魔法
SKILLS = {HIT: {"delay": 30, "spell_delay": 0, "affected": 0, "select_map": False}, HEAL: {"delay": 15, "spell_delay": 20, "affected": 0, "select_map": False},
          BLAST: {"delay": 15, "spell_delay": 35, "affected": 0, "select_map": False}, BIND: {"delay": 25, "spell_delay": 0, "affected": 13, "select_map": False},
          FIELD: {"delay": 15, "spell_delay": 25, "affected": 0, "select_map": True}}
NOTHING = {"role_update": {}, "role_update_by_status": {}}
CALM, RUSH = {"id": 2, "on_turn_start": False}, {"id": 109, "on_turn_start": False}


def fighter(side, spd, hp, pos=(0, 0)):
    return S.unit(side, "u", 1, 1, {S.MAX_HP: hp, S.MAX_EP: 100, S.SPD: spd}, pos)


class Server:
    """最小的战斗服务器：每下固定伤害，敌人和自动战斗随机出手。faults 里写要故意犯的错。"""

    def __init__(self, team, bench, enemies, damage=40, seed=0, faults=()):
        self.rng, self.damage, self.faults = random.Random(seed), damage, set(faults)
        self.battle = S.create([fighter(S.PLAYER, spd, hp, (i, 10)) for i, (spd, hp) in enumerate(team)], bench,
                               [fighter(S.ENEMY, spd, hp, (i, 0)) for i, (spd, hp) in enumerate(enemies)])
        self.enemies, self.bonuses = enemies, [CALM] * 4
        self.retargets = 0

    def client(self):
        team = [(u["hp"], u["attrs"][S.SPD]) for u in self.battle["units"].values() if u["side"] == S.PLAYER]
        bench = min(o for o, u in self.battle["units"].items() if u["side"] == S.ENEMY) - len(team)
        return Client(self, team, bench, lambda role, lv: tuple(reversed(self.enemies[role])), SKILLS.get, {109: 21}.get)

    def __call__(self, cmd, ints, strs):
        battle, line = self.battle, json.dumps(T.payload(self.battle["line"]))
        if cmd == 117:
            start = {"mob_ids": list(range(len(self.enemies))), "mob_lv": 1, "at_bonus": self.bonuses, "timeline": json.loads(line),
                     "map_deployment": {str(o): {} for o in battle["units"]}}
            return [(201, [], ["1"]), (201, [], [json.dumps(start)])]
        if cmd == 114:
            return [(218, [], [line])]
        if cmd == 109:
            return [(211, [], ["[]"])] + ([(211, [], ["[]"])] if "twice" in self.faults else [])
        if cmd == 107:
            return [(209, [], [])]
        if cmd == 115:
            return []
        me = S.current(battle)
        if cmd == 101:                                             # 手动攻击、咏唱发动
            targets, skill = [o - 1 for o in json.loads(strs[1])], json.loads(strs[2])
            me["spelling"] = None
            return self.strike(me, targets, skill)
        if cmd == 103:
            foe = S.nearest(me, S.foes(battle, me))["order"]
            return self.spell(me, ints[1], me["order"] if ints[1] == HEAL else foe)
        if cmd in (104, 105):
            return self.idle(me, cmd + 102)
        foes = S.foes(battle, me)
        pick = self.rng.random()
        if pick < 0.2:
            return self.spell(me, BLAST, self.rng.choice(foes)["order"])
        if pick < 0.3:
            return self.spell(me, HEAL, self.rng.choice(S.alive(battle, me["side"]))["order"])
        if pick < 0.35:
            return self.spell(me, FIELD, foes[0]["order"])
        if pick < 0.45:
            return self.idle(me, 207)
        return self.strike(me, [u["order"] for u in self.rng.sample(foes, self.rng.randint(1, len(foes)))], self.rng.choice((HIT, BIND)))

    def spell(self, me, skill, target):
        me["spelling"] = {"skill": skill, "point": [3, 3], "ally": False} if skill == FIELD else {"skill": skill, "target": target, "ally": skill == HEAL}
        return self.finish(me, SKILLS[skill]["spell_delay"], [(205, [me["order"]], [self.info(me)])], [])

    def idle(self, me, cmd):
        return self.finish(me, T.MOVE_TARRY, [(cmd, [], ['{"x": 1, "y": 1}'])], [])

    @staticmethod
    def info(unit):
        s = unit["spelling"]
        return json.dumps({"skill_id": s["skill"], "target_point": s.get("point") and {"x": s["point"][0], "y": s["point"][1]}, "target_uid": "",
                           "target_battle_order": s["target"] + 1 if "target" in s else 0})

    def strike(self, me, targets, skill):
        units = self.battle["units"]
        for o in targets:
            S.change(units[o], hp=self.damage if skill == HEAL else -self.damage)
        shown = {str(o): {"diff_hp": 0, "is_delay": skill == BIND} for o in targets}
        attack = {"caster": [me["order"]], "skill": skill, "is_main_skill": True, "attackees_info": shown, "extra_status": {}, "cost_update": NOTHING,
                  "roles_data_update": {"role_update": {str(o): {"hp": units[o]["hp"]} for o in targets}, "role_update_by_status": {}}}
        shift = SKILLS[skill]["affected"]
        return self.finish(me, SKILLS[skill]["delay"], [(203, [], ['{"x": 1, "y": 1}'])], [attack], targets, shift)

    def finish(self, me, tarry, opening, attacks, affected=(), shift=0):
        battle = self.battle
        T.act(battle["line"], 0 if self.bonuses[0] is RUSH else tarry, me["attrs"][S.SPD], affected, shift)
        self.bonuses = self.bonuses[1:] + [self.rng.choice([CALM, CALM, RUSH])]
        down = S.bury(battle)
        out = [*opening, (225, [4], [json.dumps(attacks), "[]"])]
        if "keep target" not in self.faults:
            for unit in S.retarget(battle, down):
                self.retargets += 1
                out.append((215, [unit["order"]], [self.info(unit)]))
        won = S.winner(battle)
        end = [(202, [], ["true", "{}", "[]"] if won == S.PLAYER else ["false"])] if won and "no end" not in self.faults else []
        turn = [(226, [], [json.dumps(T.payload(battle["line"])), json.dumps(self.bonuses[-1])])]
        return out + (turn + end if "late end" in self.faults else end + turn)


def test_delay_matches_client():
    assert T.delay(30, 80) == 37 and T.delay(20, 95) == 21
    assert T.delay(30, 200) == T.delay(30, 130) == 23              # SPD 上限 130
    assert T.delay(30, 0) == 0 and T.delay(0, 80) == 0


def test_line_order():
    line = T.start({0: 50, 1: 100, 5: 100})
    assert line == [[1, 0], [5, 0], [0, 20]]
    T.act(line, 20, 100)
    assert line == [[5, 0], [0, 20], [1, 20]]                      # 同延迟排到最后
    T.act(line, 20, 100, [0], -30)
    assert line == [[0, 0], [1, 20], [5, 20]]                      # 提前不低于 0
    T.interrupt(line, 5)
    assert line == [[5, 0], [0, 1], [1, 21]]
    T.remove(line, 5)
    assert line == [[0, 0], [1, 20]]
    T.revive(line, 5, 100)
    assert line == [[0, 0], [1, 20], [5, 20]]
    assert T.payload(line)["timeline_infos"]["5"] == {"order": 5, "id": 3, "delay": 20}


def test_push_keeps_untouched_first():
    line = [[0, 0], [1, 10], [2, 25]]
    T.push(line, [1], 15)
    assert line == [[0, 0], [2, 25], [1, 25]]


def by_client_ids(line, changes, head=None):
    """客户端 TimeLineCtrl 的写法：每个单位带名次 ID，被推迟的 +10000，行动者再 +10000，按 (延迟, ID) 排。"""
    rows = []
    for i, (order, delay) in enumerate(line):
        rows.append((max(0, delay + changes.get(order, 0)), i + 1 + (10000 if order in changes else 0) + (10000 if order == head else 0), order))
    return [[order, delay] for delay, _, order in sorted(rows)]


def test_line_matches_client_ids():
    rng = random.Random(1)
    for _ in range(3000):
        battle = S.create([fighter(S.PLAYER, rng.choice((40, 80, 100)), 10) for _ in range(3)], 0, [fighter(S.ENEMY, rng.choice((40, 80, 100)), 10) for _ in range(3)])
        line = battle["line"]
        want = [list(x) for x in line]
        for _ in range(6):
            tarry, shift, extra = rng.choice((0, 20, 30)), rng.choice((0, 0, 13, 25, -10, -40)), rng.choice((0, 0, 10, -10))
            hit, more = rng.sample(range(6), rng.randint(0, 3)), rng.sample(range(6), 2)
            head = line[0][0]
            changes = {o: shift for o in hit} if shift else {}
            changes[head] = changes.get(head, 0) + T.delay(tarry, 80)
            want = by_client_ids(want, changes, head)
            base = want[0][1]
            want = [[o, d - base] for o, d in want]
            T.act(line, tarry, 80, hit, shift)
            if extra:
                want = by_client_ids(want, {o: extra for o in more})
            T.push(line, more, extra)
            S.bury(battle)
            want = [[o, d - want[0][1]] for o, d in want]
            assert line == want


def test_enemy_orders_start_after_bench():
    battle = S.create([fighter(S.PLAYER, 100, 10)], 2, [fighter(S.ENEMY, 90, 10)])
    assert list(battle["units"]) == [0, 3] and battle["units"][3]["order"] == 3


def test_change_clamps_and_reports_real_difference():
    u = fighter(S.PLAYER, 100, 50)
    assert S.change(u, hp=-30, ep=10, cp=230) == {"hp": -30, "ep": 0, "cp": 200}
    assert S.change(u, hp=-80) == {"hp": -20, "ep": 0, "cp": -200}         # 倒下的 CP 归零
    assert S.change(u, hp=30) == {"hp": 30, "ep": 0, "cp": 0}


def three():
    battle = S.create([fighter(S.PLAYER, 100, 10, (0, 0)), fighter(S.PLAYER, 100, 10, (1, 0))], 0,
                      [fighter(S.ENEMY, 90, 10, p) for p in ((5, 0), (9, 0), (2, 0))])
    return battle, battle["units"]


def test_retarget_foe_to_nearest_alive():
    battle, units = three()
    units[0]["spelling"] = {"skill": 3, "target": 4, "ally": False}
    assert S.retarget(battle, S.bury(battle)) == []
    units[4]["hp"] = 0
    down = S.bury(battle)
    assert down == [4] and S.retarget(battle, down) == [units[0]] and units[0]["spelling"]["target"] == 2


def test_retarget_ally_to_self_and_point_untouched():
    battle, units = three()
    units[0]["spelling"] = {"skill": 2, "target": 1, "ally": True}
    units[2]["spelling"] = {"skill": 5, "point": [1, 1], "ally": False}
    units[1]["hp"] = 0
    assert S.retarget(battle, S.bury(battle)) == [units[0]] and units[0]["spelling"]["target"] == 0


def test_revival_keeps_its_fallen_target():
    battle, units = three()
    units[1]["hp"] = 0
    S.bury(battle)
    units[0]["spelling"] = {"skill": 2, "target": 1, "ally": True, "fallen": True}      # 对已经倒下的队友咏唱
    assert S.retarget(battle, S.bury(battle)) == [] and S.retarget(battle, [1]) == []
    assert units[0]["spelling"]["target"] == 1


def test_dead_caster_drops_spell():
    battle, units = three()
    units[0]["spelling"] = {"skill": 2, "target": 1, "ally": True}
    units[0]["hp"] = units[1]["hp"] = 0
    assert sorted(S.bury(battle)) == [0, 1] and units[0]["spelling"] is None
    assert S.winner(battle) == S.ENEMY and [o for o, _ in battle["line"]] == [2, 3, 4]


def test_winner():
    battle, units = three()
    assert S.winner(battle) is None
    for o in (0, 1, 2, 3, 4):
        units[o]["hp"] = 0
    assert S.winner(battle) == S.PLAYER


def test_pillars_need_not_fall():
    battle, units = three()
    foes = [u for u in units.values() if u["side"] == S.ENEMY]
    foes[0]["passives"] = [S.PILLAR]
    foes[0]["hp"] = 0
    assert S.winner(battle) is None                                # 石柱倒了，别的还在
    foes[0]["hp"] = 1
    for u in foes[1:]:
        u["hp"] = 0
    assert S.winner(battle) == S.PLAYER
    for u in foes:
        u["passives"], u["hp"] = [S.PILLAR], 1
    assert S.winner(battle) is None                                # 只有石柱的编成：要打倒才算


# ---- 客户端模型 ----
TEAM, FOES = [(95, 300), (80, 300), (110, 300), (60, 300)], [(90, 200), (70, 200), (120, 200)]


def test_random_battles_never_hang_or_resync():
    results, retargets, casts = set(), 0, 0
    for seed in range(120):
        rng = random.Random(seed)
        server = Server([(rng.randint(5, 150), rng.randint(60, 400)) for _ in range(rng.randint(1, 4))], rng.randint(0, 4),
                        [(rng.randint(5, 150), rng.randint(60, 400)) for _ in range(rng.randint(1, 5))], seed=seed)
        client = server.client()
        results.add(client.fight(auto=seed % 3))
        assert client.resyncs == []
        retargets += server.retargets
        casts += sum(1 for side, cmd, _ in client.log if (side, cmd) == ("C", 101))
    assert results == {True, False} and retargets > 20 and casts > 100


def test_manual_actions():
    server = Server(TEAM, 1, FOES)
    script = [("attack", [5], HIT, (1, 1)), ("spell", BLAST, (1, 1)), ("move", (2, 2)), ("wait",), ("spell", HEAL, (0, 0)), ("spell", FIELD, (3, 3))]
    client = server.client()
    client.fight(choose=lambda c, u: script[c.turns % len(script)] if script[c.turns % len(script)][0] != "attack" else ("attack", [c.alive("enemy")[0].order], HIT, (1, 1)))
    assert client.resyncs == []
    assert {101, 103, 104, 105, 111} <= {cmd for side, cmd, _ in client.log if side == "C"}


@pytest.mark.parametrize("fault, message", [("no end", "没有收到 202"), ("late end", "没有收到 202"), ("twice", "在等 .*收到 211"), ("keep target", "已经离场")])
def test_model_reports_faults(fault, message):
    with pytest.raises(Hang, match=message):
        for seed in range(40):
            Server(TEAM, 0, FOES, seed=seed, faults=[fault]).client().fight()


def test_model_reports_dead_left_in_line(monkeypatch):
    server = Server(TEAM, 0, FOES)
    monkeypatch.setattr(S, "bury", lambda battle: [])
    client = server.client()
    client.open()
    while len(S.alive(server.battle)) == len(TEAM + FOES):
        client.turn()
    assert [turn for turn, _, _ in client.resyncs] == [client.turns]


def test_model_ignores_attacks_outside_attack_turns():
    server = Server(TEAM, 0, FOES)
    hit = json.dumps([{"caster": [0]}])
    client = server.client()
    client.server = lambda cmd, ints, strs: [(m[0], m[1], [hit, "[]"]) if m[0] == 225 and cmd == 105 else m for m in server(cmd, ints, strs)]
    client.open()
    with pytest.raises(Hang, match="不演"):
        for _ in range(20):
            client.turn(choose=lambda c, u: ("wait",))


def test_wrong_answer_hangs():
    server = Server(TEAM, 0, FOES)
    client = Client(lambda cmd, ints, strs: [(m[0] + 1 if m[0] == 206 else m[0], *m[1:]) for m in server(cmd, ints, strs)], [(300, spd) for spd, _ in TEAM], 0,
                    lambda role, lv: tuple(reversed(FOES[role])), SKILLS.get)
    client.open()
    with pytest.raises(Hang, match=r"在等 \(206,\)，收到 207"):
        for _ in range(20):
            client.turn(choose=lambda c, u: ("move", (1, 1)))
