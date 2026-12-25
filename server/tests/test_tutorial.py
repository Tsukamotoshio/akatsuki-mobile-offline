"""新手教学（services/tutorial）：按规则文件接着开、服务器完成的几个、Skip、跳过设置。手写的小表，规则用入库的那一份。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.ids import C_QUEST, C_TRIGGER, S_EXPLORATION, S_QUEST, S_TRIGGER       # noqa: E402
from server.core.dispatch import Router                             # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.modules import exploration, quest as quest_module, trigger as trigger_module                           # noqa: E402
from server.net.rpc import Rpc                                      # noqa: E402
from server.services import quest as Q                              # noqa: E402
from server.services import tutorial as TU                          # noqa: E402
from server.tests import test_story as TS                           # noqa: E402
from server.tests.test_trigger_service import BLANK                 # noqa: E402

GOLD = TS.GOLD
STEPS = {9009: 4, 9076: 2, 9012: 4, 9020: 3, 9014: 2}


class Design(TS.Design):
    """任务都是真的编号；每个教学：95nn1 开，95nn9 完成，9014 的开还送 50 块。"""
    def __init__(self):
        super().__init__()
        row, tut = self.tables["quest"][1], {q: TU.start_trigger(q) for q in TU.rules()} | {9040: 95401}
        for q in (102, 103, 201, 41001, 41002, 41006, *tut):
            self.tables["quest"][q] = {**row, "_id": q, "_type": 32 if q in tut else 1, "_stepCount": STEPS.get(q, 1), "_stepTriggersOnCheck": [0] * 20, "_triggerOnReward": 0}
        for q, t in tut.items():
            gift = {"_aCurrEnabled": True, "_aCurrType": GOLD, "_aCurrVal": 50} if q == 9014 else {}
            for tid, act in ((t, TS.act(2, q)), (t + 8, TS.act(1, q)), *((t + n - 1, TS.act(3, q, n)) for n in range(2, STEPS.get(q, 1) + 1))):
                self.tables["trigger"][tid] = {**BLANK, **TS.ACTIONS, "_id": tid, **act, **(gift if tid == t else {})}
        self.tables["trigger"][95099] = {**BLANK, **TS.ACTIONS, "_id": 95099}
        self.tables["trigger"][2090050] = {**BLANK, **TS.ACTIONS, "_id": 2090050, "_aCurrEnabled": True, "_aCurrType": GOLD, "_aCurrVal": 7}
        self.tables["trigger"][2095121] = {**BLANK, **TS.ACTIONS, "_id": 2095121, "_aCurrEnabled": True, "_aCurrType": GOLD, "_aCurrVal": 3}
        self.tables["trigger"][98512] = {**BLANK, **TS.ACTIONS, "_id": 98512, **TS.act(4, 9014)}
        self.tables["trigger"][98513] = {**BLANK, **TS.ACTIONS, "_id": 98513, **TS.act(2, 9014)}


@pytest.fixture(autouse=True)
def design(monkeypatch):
    monkeypatch.setattr(TS, "D", Design())


def done(*qids):
    return {"quests": {str(q): {"id": q, "status": Q.COMPLETED, "completed_step": 1, "pending_step": 0} for q in qids}}


def open_ones(s):
    return sorted(int(q) for q, v in s["quests"].items() if v["status"] == Q.PENDING)


def test_the_prologue_chain_opens_one_after_another():
    s = done(101)
    TS.play(s, "force_accept", 102)
    told = TS.play(s, "force_finish", 102)
    assert all(Q.get(s, q)["status"] == Q.COMPLETED for q in (9001, 9002, 9003)) and open_ones(s) == [9018]
    assert told[-3:] == [(512, 1, 95181), (513, 9018), (530, 9018, 1)]                              # 客户端看「完成到第 1 步」显示指引
    TS.play(s, "client_trigger", 95189)
    assert open_ones(s) == [9009]
    TS.play(s, "client_trigger", 95099)                                                             # 起完名
    assert open_ones(s) == [9004] and TS.CUR.get(s, GOLD) == 7                                      # 送抽卡用的票
    TS.play(s, "happened", "event", "gacha")
    assert open_ones(s) == []                                                                       # 翻卡动画的时候先不开
    TS.play(s, "refresh")
    assert open_ones(s) == [9013]
    TS.play(s, "happened", "event", "gacha")
    assert open_ones(s) == [9013]
    for q in (9013, 9047, 9010, 9072):
        TS.play(s, "client_trigger", TU.start_trigger(q) + 8)
    assert open_ones(s) == [9021]
    TS.play(s, "force_finish", 41001)
    assert open_ones(s) == [9068]
    TS.play(s, "force_accept", 41002)                                                               # 进第一场训练战斗
    assert open_ones(s) == [9070, 41002]


def test_an_early_name_change_does_not_finish_a_tutorial_that_opens_later():
    s = done(9018)
    s["quests"].pop("9018")
    TS.play(s, "client_trigger", 95099)
    s["quests"].update(done(102, 9018)["quests"])
    TS.play(s, "refresh")
    assert open_ones(s) == [9009]


def test_a_step_can_open_a_tutorial():
    s = {"quests": {"201": {"id": 201, "status": Q.PENDING, "completed_step": 3, "pending_step": 0}}}
    TS.play(s, "refresh")
    assert open_ones(s) == [201]
    s["quests"]["201"]["completed_step"] = 4
    TS.play(s, "refresh")
    assert open_ones(s) == [201, 9015]


def test_skip_finishes_every_tutorial_the_client_names():
    s = done(102, 9018, 41006, 9019)
    s["quests"]["9009"] = done(9009)["quests"]["9009"]
    TS.play(s, "refresh")
    assert open_ones(s) == [9004, 9076]
    router = Router()
    trigger_module.register(router)
    c = TS.ctx(s)
    router.dispatch(c, Rpc.make(S_TRIGGER, u32=[[257], [95762, 95769, 95122, 95123, 95124, 95129, 11, 1]]))
    c.commit()
    finished = [r.u32[1][0] for r in c.out if r.index == C_QUEST and r.u32[0] == (514,)]
    assert finished == [9076, 9012] and open_ones(s) == [9004, 9020]                                # 没开的 9012 先接再完成；剧情任务（触发器 11）不受影响
    assert "1" not in s["quests"]


def test_practice_items_come_with_the_tutorial_even_when_it_is_skipped():
    s = done(9076)
    TS.play(s, "refresh")
    assert open_ones(s) == [9012] and TS.CUR.get(s, GOLD) == 3
    s = {"quests": {}}
    TS.play(s, "skip_tutorials", [95129, 95149])
    assert Q.get(s, 9012)["status"] == Q.get(s, 9014)["status"] == Q.COMPLETED and TS.CUR.get(s, GOLD) == 53
    TS.play(s, "skip_tutorials", [95129, 95149])
    assert TS.CUR.get(s, GOLD) == 53


def test_restarting_a_tutorial_does_not_give_the_gift_again():
    s = done(9051)
    TS.play(s, "refresh")
    assert open_ones(s) == [9014] and TS.CUR.get(s, GOLD) == 50
    TS.play(s, "client_trigger", 95142)
    assert Q.get(s, 9014)["completed_step"] == 2
    told = TS.play(s, "client_trigger", 98512)                                                      # 点进画面：放弃再重新接，步骤从头，不再送东西
    assert told[:3] == [(512, 1, 98512), (516, 9014), (512, 1, 98513)] and open_ones(s) == [9014]
    assert Q.get(s, 9014)["completed_step"] == 1 and TS.CUR.get(s, GOLD) == 50


def test_skipping_all_tutorials_and_catching_up_quietly_at_login():
    skip = {"skip_quests": lambda: TU.guides(TS.D)}
    s = done(102, 103, 41001, 41006)
    TS.play(s, "force_accept", 9018)
    router = Router()
    quest_module.register(router)
    c = TS.ctx(s, **skip)
    router.dispatch(c, Rpc.make(S_QUEST, u32=[[256]]))
    c.commit()
    assert not [r for r in c.out if r.index == C_TRIGGER or r.index == C_QUEST and r.u32[0] in ((513,), (514,))]           # 接下来有整份同步
    assert all(Q.get(s, q)["status"] == Q.COMPLETED for q in (9018, 9009, 9072, 9070, 9014, 9048)) and open_ones(s) == [] and "9015" not in s["quests"]
    TS.play(s, "client_trigger", 95401, **skip)
    assert Q.get(s, 9040)["status"] == Q.COMPLETED                                                  # 客户端自己开的也当场完成


def test_guides_the_client_starts_itself_are_only_finished_for_a_player_who_skips():
    s = done(205)
    TS.play(s, "refresh")
    TS.play(s, "client_trigger", TU.start_trigger(9083) + 8)
    assert "9085" not in s["quests"]                                                                # 等玩家点「所持物」，客户端自己接
    TS.play(s, "refresh", skip_quests=lambda: TU.guides(TS.D))
    assert Q.get(s, 9085)["status"] == Q.get(s, 9086)["status"] == Q.COMPLETED


def test_items_given_while_catching_up_at_login_reach_the_client():
    s = done(9076)
    c = TS.ctx(s)
    router = Router()
    quest_module.register(router)
    router.dispatch(c, Rpc.make(S_QUEST, u32=[[256]]))
    c.commit()
    assert TS.CUR.get(s, GOLD) == 3 and [r.index for r in c.out if r.index not in (C_QUEST, C_TRIGGER)]


def test_a_tutorial_can_not_be_given_up_for_its_gift():
    s = done(9051)
    TS.play(s, "refresh")
    with pytest.raises(Q.Refused):
        TS.play(s, "abort", 9014)
    assert open_ones(s) == [9014] and TS.CUR.get(s, GOLD) == 50


def test_a_start_trigger_from_the_client_brings_the_items_too():
    s = done(9076)
    TS.play(s, "client_trigger", 95121)
    assert open_ones(s) == [9012] and TS.CUR.get(s, GOLD) == 3


def test_every_rule_refers_to_a_tutorial_or_a_quest_and_ends():
    rules = TU.rules()
    assert set(rules) <= set(TU.IDS)
    for qid, rule in rules.items():
        seen, todo = set(), [n if isinstance(n, int) else n[0] for n in rule["after"]]
        while todo:
            n = todo.pop()
            assert n != qid, "教学 %d 绕回自己" % qid
            if n in rules and n not in seen:
                seen.add(n)
                todo += [m if isinstance(m, int) else m[0] for m in rules[n]["after"]]


def test_drawing_finishes_the_gacha_lesson_and_looks_again_after_the_cards():
    s, started = done(101, 102, 9001, 9002, 9003, 9018, 9009), []
    TS.play(s, "refresh")
    assert open_ones(s) == [9004]
    ctx = TS.ctx(s)
    ctx.timer = lambda *args: started.append(args)
    quest_module.gacha_drawn(ctx)
    ctx.commit()
    ctx.run_later()
    assert open_ones(s) == [] and [(seconds, key) for seconds, _, key, _ in started] == [(quest_module.GACHA_DELAY, "gacha")]
    for busy in ("in_battle", "dungeon_run", "story_battle_clearing"):
        ctx = TS.ctx({**s, busy: 1})
        started[0][1](ctx)
        assert not ctx.out
    ctx = TS.ctx(s)
    started[0][1](ctx)
    ctx.commit()
    assert open_ones(s) == [9013]


def test_coming_to_town_looks_at_the_story_again():
    events, started = Events(), []
    quest_module.subscribe(events)
    ctx = TS.ctx({})
    ctx.events, ctx.timer = events, lambda *args: started.append(args)
    for name in ("Sync", "SwitchCity", "UpdateLocation"):
        router = Router()
        exploration.register(router)
        ctx.design = TS.D
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(exploration.CT, "city_maps", lambda design: {})
            router.dispatch(ctx, Rpc.make(S_EXPLORATION, u32=[[exploration.M.up[name]], [1]]))
    ctx.run_later()
    assert [(seconds, fn) for seconds, fn, *_ in started] == [(quest_module.TOWN_DELAY, quest_module.settle)] * 3
