"""剧情战里的教学（services/battle_guide），和它用到的几处：打不死的敌人、客串的队伍、指定站位。技能是编的，不依赖游戏数据。"""
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import battle_flow as BF                      # noqa: E402
from server.services import battle_guide as BG                     # noqa: E402
from server.services import quest as Q                             # noqa: E402
from server.services.battle import skill as K                      # noqa: E402
from server.services.battle import start as BS                     # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import status as ST                    # noqa: E402
from server.tests.test_battle_turn import ART, CRAFT, Design, HEAL_ART, SCRAFT       # noqa: E402

GUIDES = {1: "craft", 2: "arts", 3: "scraft"}


def person(order, side, skills=(), role=0, **extra):
    return {"order": order, "side": side, "uid": "u%d" % order, "role": role or 10 + order, "hp": 50, "ep": 0, "cp": 0, "attrs": {1: 0, S.MAX_HP: 100, S.MAX_EP: 100, S.MAX_CP: 200},
            "status": [], "skills": list(skills), "spelling": None, **extra}


class Fight:
    """一场教学战。told：给剧情引擎的话 [(教学, 完成了没有)]。"""

    def __init__(self, monkeypatch, *team, lessons=((1, "craft", 1, 0), (2, "arts", 1, 0), (3, "scraft", 1, 0))):
        self.done, self.told, units = set(), [], [*team, person(8, S.ENEMY)]
        self.battle = {"units": {u["order"]: u for u in units}, "info": {"trigger_id": 60007}, "ready": False}
        self.act = SimpleNamespace(battle=self.battle, skill=lambda sid: K.load(Design(), sid))
        self.ctx = SimpleNamespace(design=SimpleNamespace(skip_quests=frozenset()), session={"quests": {}}, state=lambda key: self.battle)
        monkeypatch.setattr(BG.TU, "lessons", lambda design, s, trigger: [one for one in lessons if one[0] not in self.done])
        monkeypatch.setattr(BG.story, "play", self._play)
        monkeypatch.setattr(BG.state, "current", lambda battle: battle["units"][self.now])
        BG.opened(self.ctx)

    def _play(self, ctx, ask, qid, done=False):
        self.told.append((qid, done))
        self.ctx.session["quests"][str(qid)] = {"status": Q.COMPLETED if done else Q.PENDING}
        if done:
            self.done.add(qid)

    def turn(self, order):
        self.now = order
        return BG.before_turn(self.ctx, self.act)

    def strike(self, sid):
        BG.before_strike(self.ctx, self.act, self.act.skill(sid))


def test_each_kind_of_skill_is_taught_and_the_last_one_ends_the_battle(monkeypatch):
    fight = Fight(monkeypatch, person(0, S.PLAYER, (CRAFT, ART, SCRAFT)))
    foe = fight.battle["units"][8]
    S.change(foe, hp=-99)
    assert foe["hp"] == 1                                          # 没练完之前打不死
    assert fight.turn(8) == {} and fight.told == []
    assert fight.turn(0) == {0: {"cp": 20}} and fight.told == [(1, False)]                          # CP 不够的补够
    fight._play(None, "lesson", 1, True)                           # 客户端自己报告完成
    assert fight.turn(0) == {0: {"ep": 20}} and fight.told[-1] == (2, False)
    fight._play(None, "lesson", 2, True)
    assert fight.turn(0) == {0: {"cp": K.S_CRAFT_CP}} and fight.told[-1] == (3, False)
    fight.strike(SCRAFT)
    assert fight.told[-1] == (3, True) and fight.battle["last_blow"] and BG.KEY not in fight.battle
    S.change(foe, hp=-99)
    assert foe["hp"] == 0


def test_a_lesson_nobody_can_follow_is_passed(monkeypatch):
    fight = Fight(monkeypatch, person(0, S.PLAYER, (HEAL_ART,)))   # 只有回复的アーツ：指引要的是对敌人用的
    assert fight.turn(0) == {} and fight.told == [(1, True), (2, True), (3, True)]
    assert BG.KEY not in fight.battle and fight.battle["units"][8]["floor"] == 0 and "last_blow" not in fight.battle


def test_a_lesson_waits_for_its_role_and_is_passed_when_the_skill_is_sealed(monkeypatch):
    fight = Fight(monkeypatch, person(0, S.PLAYER, (CRAFT,), 302), person(1, S.PLAYER, (CRAFT,), 201), lessons=((1, "craft", 1, 201),))
    assert fight.turn(0) == {} and fight.told == []
    assert fight.turn(1) and fight.told == [(1, False)]
    fight.battle["units"][1]["status"].append({"case": ST.NO_CRAFT})
    assert fight.turn(1) == {} and fight.told[-1] == (1, True)
    fight = Fight(monkeypatch, person(0, S.PLAYER, (CRAFT,), 302), person(1, S.PLAYER, (CRAFT,), 201, hp=0), lessons=((1, "craft", 1, 201),))
    assert fight.turn(0) == {} and fight.told == [(1, True)]       # 该练的人倒下了


def test_a_battle_without_lessons_is_left_alone(monkeypatch):
    fight = Fight(monkeypatch, person(0, S.PLAYER, (CRAFT,)), lessons=())
    assert fight.turn(0) == {} and BG.KEY not in fight.battle and "floor" not in fight.battle["units"][8]


def test_a_battle_can_say_where_everyone_stands():
    place = BS.deployment([0, 0, 1, 0], 3, 3, {"ours": [[8, 10], [9, 10]], "foes": [[8, 7], [7, 6]]})
    cell = lambda i: (place[str(i)]["position"]["x"], place[str(i)]["position"]["y"])
    assert [cell(0), cell(1), cell(3), cell(4)] == [(8, 10), (9, 10), (8, 7), (7, 6)] and cell(2) not in (cell(0), cell(1))


def test_guests_replace_the_roles_the_client_knows_before_the_battle(monkeypatch):
    sent = []
    monkeypatch.setattr(BF, "role_messages", lambda design, s: [("roles", s["roles_owned"], sorted(o["iids"] == {"1": 7} for o in s["orbments"].values()))])
    monkeypatch.setattr(BF.LV, "messages", lambda design, s: ["levels"])
    monkeypatch.setattr(BF.start, "kits", lambda *a: "kits")
    for name in ("RoleData", "Crafts", "craft_data"):
        monkeypatch.setattr(BF, name, lambda *a: None)
    ctx = SimpleNamespace(design=None, session={"roles_owned": [201], "deploy": [201]}, defer=lambda fn: sent.extend(fn()))
    side = BF.guest_side(ctx, {"roles": [90001, 90002], "quartz": {"1": 7}})
    assert [rid for rid, _ in side["starters"]] == [90001, 90002] and side["bench"] == [] and side["kits"] == "kits"
    assert sent == [("roles", [90001, 90002], [True, True]), "levels"] and ctx.session["roles_owned"] == [201]


@pytest.mark.parametrize("hp, amount, left", [(50, -99, 1), (1, -5, 1), (0, -5, 0), (0, 30, 30)])
def test_the_floor_only_stops_damage(hp, amount, left):
    foe = person(8, S.ENEMY, hp=hp, floor=1)
    S.change(foe, hp=amount)
    assert foe["hp"] == left
