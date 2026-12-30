"""倒计时归零进最终阶段的敌人（services/battle/final）、按分数算的战斗、敌人给自己人放支援招式。不依赖游戏数据。"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import effect as E                     # noqa: E402
from server.services.battle import final as F                      # noqa: E402
from server.services.battle import note as N                       # noqa: E402
from server.services.battle import passive as P                    # noqa: E402
from server.services.battle import skill as K                      # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import status as ST                    # noqa: E402
from server.services.battle import turn as T                       # noqa: E402
from server.tests import test_battle_turn as B                     # noqa: E402
from server.tests.test_battle_skill import Rng, battle, pick, unit  # noqa: E402

CLOCK, LIMITER, SAY, BIG, GUARD = 9001, 517, 77, B.LINE, 706


class Design(B.Design):
    def row(self, table, rid):
        if table == "skill" and rid == SAY:
            return {**B.skill(SAY), "_type": 3, "_power": 0, "_skillTarget": B.MYSELF, "_name": SAY, "_delay": 0}
        if table == "text_jp" and rid == SAY:
            return {"_text": "最終制御装置解除！"}
        return super().row(table, rid)

    def table(self, name):
        return {524: {"_id": 524, "_case": 524, "_iconId": 1, "_event": 0, "_excludingGroupId": 0}} if name == "status" else {}


@pytest.fixture
def raid(monkeypatch):
    """BOSS 会普通战技和大技，带一个跟班；倒计时 2 回合。"""
    monkeypatch.setattr(N, "icon", lambda design, case, key: case)
    boss, minion = unit(S.ENEMY, (6, 5), (B.CRAFT, BIG), cp=100), unit(S.ENEMY, (7, 5))
    b = battle([unit(S.PLAYER, (5, 5), (B.SCRAFT,), hp=10 ** 6, cp=100)], [boss, minion])
    b["info"], b["ai_skill"] = {"type": S.SCORED}, 100
    _, boss, minion = b["units"].values()
    boss["full"], minion["full"] = boss["hp"], minion["hp"]
    for u, case in ((boss, LIMITER), (minion, GUARD)):
        u["opening"].append({"_type": K.PASSIVE, "chance": 100, "cast": K.SELF, "adds": [{**N.plain(case, (0, 2, 50) if case == LIMITER else (0, 1, 50)), "id": case}]})
    F.arm(Design(), b, {"clock": CLOCK, "turns": 2, "say": SAY, "lift": (LIMITER,), "speed": 50, "skill": BIG, "guard": (GUARD,)})
    P.opening(b, {}.get, B.RULES, random.Random(0))
    return b


def act(b, order):
    """轮到 order 的一手，返回演出。分数要在演出之后单独报一次，不然客户端下一手开始时归零。"""
    b["line"].sort(key=lambda x: x[0] != order)
    b["ready"], sent = True, []
    T.Turn(b, lambda sid: K.load(Design(), sid), {**B.RULES, "ai_skill": 100}, Rng(1), lambda *m: sent.append(m), lambda won: ["true", "{}", "[]"]).act(T.AUTO)
    assert [ints for cmd, ints, _ in sent if cmd in (T.POLLING, T.SCORE)][-1] == [S.score(b)]
    return [info for cmd, _, strs in sent if cmd == T.POLLING for text in strs for info in json.loads(text)]


def test_scenes_outside_an_action_keep_the_score(raid):
    act(raid, 0)
    sent, me = [], raid["units"][0]
    go = T.Turn(raid, lambda sid: K.load(Design(), sid), B.RULES, Rng(1), lambda *m: sent.append(m), lambda won: [])
    raid["line"].sort(key=lambda x: x[0])
    raid["ready"], raid["bonus"] = False, [{**B.BONUS.EMPTY, **next(x for x in B.POOL if x["case"] == B.BONUS.HEAL)}] * 4
    me["hp"] //= 2
    go.start()
    me["hp"] = 0
    go.again()
    texts = [strs[0] if cmd == T.START_TURN else strs[1] for cmd, _, strs in sent if cmd in (T.START_TURN, T.CONTINUE)]
    scores = [info["total_damage"] for text in texts for info in json.loads(text)]
    assert len(scores) >= 2 and set(scores) == {S.score(raid)} != {0}


def test_a_scored_enemy_gets_no_hp_from_the_bonus_slots(raid):
    heal = next(x for x in B.POOL if x["case"] == B.BONUS.HEAL and x["add"]["case"] == E.GAIN_HP)
    left = {}
    for order in (0, 1):
        unit = raid["units"][order]
        unit["hp"] //= 2
        raid["line"].sort(key=lambda x: x[0] != order)
        raid["ready"], raid["bonus"] = False, [{**B.BONUS.EMPTY, **heal}] * 4
        before = unit["hp"]
        T.Turn(raid, lambda sid: K.load(Design(), sid), B.RULES, Rng(1), lambda *m: None, lambda won: []).start()
        left[order] = unit["hp"] - before
        assert raid["bonus"][0]["case"] == B.BONUS.NONE
    assert left[0] > 0 == left[1] and "glow" not in raid["bonus"][0]


def test_the_countdown_ends_in_the_declaration_and_then_only_the_big_move(raid):
    boss = raid["units"][1]
    before = dict(boss["attrs"])
    used = [act(raid, 1)[0]["skill"] for _ in range(5)]
    assert used == [B.CRAFT, B.CRAFT, SAY, BIG, BIG]
    assert boss["attrs"][6] > before[6] and boss["attrs"][S.SPD] > before[S.SPD] and not any(s["id"] in (CLOCK, LIMITER) for s in boss["status"])
    json.dumps(raid)


def test_the_minions_lose_their_guard_when_the_boss_falls(raid):
    boss, minion = raid["units"][1], raid["units"][2]
    assert any(s["id"] == GUARD for s in minion["status"])
    boss["hp"] = 1
    act(raid, 0)
    assert boss["hp"] == 0 < minion["hp"] and not any(s["id"] == GUARD for s in minion["status"])


def test_every_scene_carries_the_score_so_far(raid):
    scenes = act(raid, 0)
    lost = sum(u["full"] - u["hp"] for u in raid["units"].values() if u["side"] == S.ENEMY)
    assert lost > 0 and {info["total_damage"] for info in scenes} == {lost} == {S.score(raid)}
    raid["units"][1]["hp"] = raid["units"][1]["full"] * 2          # 上限变大、回满的不倒扣
    assert S.score(raid) == max(0, raid["units"][2]["full"] - raid["units"][2]["hp"])


def test_enemies_support_each_other_once():
    buff, hero = B.ADDING + 516, unit(S.PLAYER, (5, 5))
    assert K.load(B.Design(), buff)["cast"] & K.TEAM
    me, mate = unit(S.ENEMY, (6, 5), (buff,)), unit(S.ENEMY, (7, 5))
    found = pick(me, [hero], [mate, me], ai_skill=100)
    assert found["skill"]["_id"] == buff
    add = K.load(B.Design(), buff)["adds"][0]
    for u in (me, mate):
        ST.attach(u, add, 1)
    assert pick(me, [hero], [mate, me], ai_skill=100)["skill"]["_id"] == B.NEAR      # 都有了就去打人
    assert pick(unit(S.PLAYER, (5, 5), (buff,)), [], [unit(S.ENEMY, (6, 5))])["skill"]["_id"] == B.NEAR      # 我方的自动战斗还不会
