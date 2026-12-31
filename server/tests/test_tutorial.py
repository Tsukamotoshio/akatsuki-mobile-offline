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
from server.services import achievement_count as AN  # noqa: E402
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
        for q in (102, 103, 104, 201, 202, 41001, 41002, 41006, *tut):
            self.tables["quest"][q] = {**row, "_id": q, "_type": 32 if q in tut else 1, "_stepCount": STEPS.get(q, 1), "_stepTriggersOnCheck": [0] * 20, "_triggerOnReward": 0}
        self.tables.update({name: {} for name in ("exploration_city", "exploration_map")})
        self.tables["airship_upgrade"] = {n: {"_shipRank": n, "_upgradePrice": 1} for n in range(9)}                 # 每升一级 100 块
        self.tables["upgrade"] = {1: {"_condition1": 0, "_param1": 0, "_condition2": 0, "_param2": 0, "_cost": 1}}
        self.tables["cost"] = {1: {"_currType": [GOLD], "_currAmount": [100], "_itemId": [], "_itemAmount": []}}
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
    assert open_ones(s) == [9004]                                                                   # 排着队，9076 还没开
    router = Router()
    trigger_module.register(router)
    c = TS.ctx(s)
    router.dispatch(c, Rpc.make(S_TRIGGER, u32=[[257], [95762, 95769, 95122, 95123, 95124, 95129, 11, 1]]))
    c.commit()
    finished = [r.u32[1][0] for r in c.out if r.index == C_QUEST and r.u32[0] == (514,)]
    assert finished == [9076, 9012] and open_ones(s) == [9004]                                      # 没开的先接再完成；剧情任务（触发器 11）不受影响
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
    skip = {"skip_quests": TU.guides(TS.D)}
    s = done(102, 103, 41001, 41006)
    TS.play(s, "force_accept", 9018)
    router = Router()
    quest_module.register(router)
    c = TS.ctx(s, **skip)
    router.dispatch(c, Rpc.make(S_QUEST, u32=[[256]]))
    c.commit()
    assert not [r for r in c.out if r.index == C_TRIGGER or r.index == C_QUEST and r.u32[0] in ((513,), (514,))]           # 接下来有整份同步
    assert all(Q.get(s, q)["status"] == Q.COMPLETED for q in (9018, 9009, 9072, 9070, 9014, 9081)) and open_ones(s) == [] and "9015" not in s["quests"]
    TS.play(s, "client_trigger", 95401, **skip)
    assert Q.get(s, 9040)["status"] == Q.COMPLETED                                                  # 客户端自己开的也当场完成


def test_guides_the_client_starts_itself_are_only_finished_for_a_player_who_skips():
    s = done(205)
    TS.play(s, "refresh")
    TS.play(s, "client_trigger", TU.start_trigger(9083) + 8)
    assert "9085" not in s["quests"]                                                                # 等玩家点「所持物」，客户端自己接
    TS.play(s, "refresh", skip_quests=TU.guides(TS.D))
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


def test_guides_on_the_main_screen_open_one_at_a_time():
    s = done(9014, 9051)
    s["quests"]["103"] = {"id": 103, "status": Q.PENDING, "completed_step": 1, "pending_step": 0}
    order = []
    TS.play(s, "refresh")
    while waiting := [q for q in open_ones(s) if q >= 9000]:
        assert len(waiting) == 1
        order += waiting
        TS.play(s, "client_trigger", TU.start_trigger(waiting[0]) + 8)
    assert order == [9073, 9080, 9090]


def test_a_tutorial_past_its_time_is_done_whether_it_was_open_or_not():
    s = done(9014, 9051)
    s["quests"]["103"] = {"id": 103, "status": Q.PENDING, "completed_step": 1, "pending_step": 0}
    TS.play(s, "refresh")
    assert open_ones(s) == [103, 9073] and "9011" not in s["quests"]
    s["quests"].update(done(103, 104)["quests"])
    TS.play(s, "refresh")
    assert all(Q.get(s, q)["status"] == Q.COMPLETED for q in (9073, 9011, 9081)) and len(open_ones(s)) == 1


def test_a_ship_tutorial_waits_until_the_ship_can_be_upgraded():
    from server.services import airship as SHIP
    ship = lambda rank: {**SHIP.new(), "rank": rank}
    s = {**done(202), "airship": ship(3), "currencies": {str(GOLD): [0, 0]}}
    TS.play(s, "refresh")
    assert "9026" not in s["quests"]                                                                # 付不起
    s["currencies"][str(GOLD)] = [100, 0]
    TS.play(s, "refresh")
    assert Q.get(s, 9026)["status"] == Q.PENDING
    s["currencies"][str(GOLD)] = [99, 0]                                                            # 花掉了
    TS.play(s, "refresh")
    assert Q.get(s, 9026)["status"] == Q.COMPLETED
    s = {**done(202), "airship": ship(4), "currencies": {}}                                         # 早就升过了
    TS.play(s, "refresh")
    assert Q.get(s, 9026)["status"] == Q.COMPLETED


def test_daily_quests_and_explorations_finish_their_tutorials():
    s = {"quests": {"9037": {"id": 9037, "status": Q.PENDING, "completed_step": 1, "pending_step": 0}, "9039": {"id": 9039, "status": Q.PENDING, "completed_step": 1, "pending_step": 0}}}
    finish = lambda chapter, chapter_str: quest_module.counted(ctx, AN.stage_cleared(TS.D, {"_book": 1, "_chapter": chapter, "_chapterStr": chapter_str, "_difficulty": 0, "_type": 0}, {}))
    ctx = TS.ctx(s)
    finish(0, 0)                                                                                    # 普通的探索地
    ctx.commit()
    assert open_ones(s) == [9037, 9039]
    finish(5, 19300)
    ctx.commit()
    assert open_ones(s) == [9037]
    TS.play(s, "happened", "event", "daily")
    assert open_ones(s) == []


@pytest.mark.parametrize("busy, then", (({}, [9090]), ({quest_module.DG.RUN: {"map": 1}}, []), ({quest_module.BF.IN: True}, [])))
def test_an_invitation_goes_away_by_itself(busy, then):
    s = done(*[q for q in TU.rules() if q not in (9080, 9090)], 102)
    waits = []
    ctx = TS.ctx(s)
    ctx.timer = lambda seconds, fn, key, always: waits.append((seconds, fn))
    TS.ST.play(ctx, "refresh")
    ctx.commit()
    ctx.run_later()
    (seconds, hide), = waits
    assert open_ones(s) == [9080] and seconds == TU.rules()[9080]["show"]
    later = TS.ctx({**s, **busy})
    later.events = Events()
    quest_module.subscribe(later.events)
    hide(later)
    later.commit()
    s = later.session
    assert open_ones(s) == then                                                                    # 收起一个再显示下一个；在地城和战斗里只收起
    TS.play(s, "tutorials")
    assert open_ones(s) == ([9090] if busy else [])                                                  # 登录：显示过的收起，没显示过的开


def test_login_finishes_what_can_not_be_practised_any_more():
    pending = lambda *qids: {"quests": {str(q): {"id": q, "status": Q.PENDING, "completed_step": 1, "pending_step": 0} for q in qids}, "currencies": {}}
    s = {**pending(9009), "player_name": "Mike"}                                                    # 名字起过了
    TS.play(s, "tutorials")
    assert Q.get(s, 9009)["status"] == Q.COMPLETED
    s = pending(9009)
    TS.play(s, "tutorials")
    assert open_ones(s) == [9009]
    s = pending(9014)                                                                               # 送的 50 花掉了
    TS.play(s, "tutorials")
    assert Q.get(s, 9014)["status"] == Q.COMPLETED
    s = {**pending(9014), "currencies": {str(GOLD): [50, 0]}}
    TS.play(s, "tutorials")
    assert open_ones(s) == [9014]


def test_login_finishes_a_ship_lesson_whose_materials_were_spent():
    from server.services import airship as SHIP
    s = {"quests": {"9016": {"id": 9016, "status": Q.PENDING, "completed_step": 1, "pending_step": 0}}, "airship": {**SHIP.new(), "rank": 0}, "currencies": {str(GOLD): [100, 0]}}
    TS.play(s, "tutorials")
    assert open_ones(s) == [9016]
    s["currencies"][str(GOLD)] = [99, 0]
    s["quests"]["9016"]["completed_step"] = 2                                                       # 材料是练到一半用掉的
    TS.play(s, "tutorials")
    assert open_ones(s) == [9016]
    s["quests"]["9016"]["completed_step"] = 1
    TS.play(s, "tutorials")
    assert Q.get(s, 9016)["status"] == Q.COMPLETED


def test_an_old_save_far_into_the_story_is_not_flooded_with_early_lessons():
    s = done(101, 102, 103, 104, 201, 9009, 41001, 41002, 41006)
    s["quests"]["9048"] = {"id": 9048, "status": Q.PENDING, "completed_step": 1, "pending_step": 0}
    TS.play(s, "tutorials")
    assert all(Q.get(s, q)["status"] == Q.COMPLETED for q in (9018, 9004, 9013, 9048, 9068, 9070, 9051)) and len(open_ones(s)) <= 1


def test_the_carnival_hint_that_blocks_its_own_button_is_never_shown():
    s = done(9014)
    TS.play(s, "refresh")
    assert open_ones(s) == [9080] and "9078" not in s["quests"]
    TS.play(s, "client_trigger", TU.start_trigger(9080) + 8)
    assert Q.get(s, 9078)["status"] == Q.COMPLETED


def test_battle_lessons_are_opened_by_the_battle_only():
    s = done(9061)
    TS.play(s, "refresh")
    assert open_ones(s) == [] and [one[:2] for one in TU.lessons(TS.D, s, 60007)] == [(9062, "arts"), (9064, "scraft")]
    assert TU.lessons(TS.D, s, 60100) == [(9065, "craft", 1, 201)] and TU.lessons(TS.D, s, 1) == []
    TS.play(s, "lesson", 9062)
    assert open_ones(s) == [9062]
    TS.play(s, "lesson", 9062, True)
    TS.play(s, "lesson", 9064, True)
    assert open_ones(s) == [] and TU.lessons(TS.D, s, 60007) == []


def test_picking_targets_is_locked_only_while_nachts_lesson_is_on():
    """9065 没完成时客户端在战斗里不让点格子和敌人：平时算做完，练它的时候才重新接，只练一次。"""
    status = lambda s: Q.get(s, 9065)["status"]
    s = {}
    TS.play(s, "tutorials")
    assert status(s) == Q.COMPLETED and [one[0] for one in TU.lessons(TS.D, s, 60100)] == [9065]
    TS.play(s, "lesson", 9065)
    assert status(s) == Q.PENDING and [one[0] for one in TU.lessons(TS.D, s, 60100)] == [9065] and TU.interrupted(s) == [9065]
    skipped = {}
    TS.play(skipped, "tutorials")
    TS.play(skipped, "skip_tutorials", [TU.start_trigger(9065) + 8])                                  # 练之前就点了 Skip
    assert status(skipped) == Q.COMPLETED and TU.lessons(TS.D, skipped, 60100) == []
    left = {"quests": {**s["quests"]}}
    TS.play(left, "tutorials")                                                                      # 没练完就断线
    assert status(left) == Q.COMPLETED and TU.lessons(TS.D, left, 60100) == [] and TU.interrupted(left) == []
    TS.play(s, "lesson", 9065, True)
    assert status(s) == Q.COMPLETED and TU.lessons(TS.D, s, 60100) == []
    TS.play(s, "tutorials")
    assert status(s) == Q.COMPLETED


def test_every_rule_refers_to_a_tutorial_or_a_quest_and_ends():
    first = lambda need: need if isinstance(need, int) else 0 if isinstance(need, dict) else need[0]
    rules = TU.rules()
    assert set(rules) <= set(TU.IDS)
    assert all("until" in rule for rule in rules.values() if rule.get("queue"))                       # 一个做不完不能堵住后面的
    for qid, rule in rules.items():
        seen, todo = set(), [first(n) for n in rule["after"]]
        while todo:
            n = todo.pop()
            assert n != qid, "教学 %d 绕回自己" % qid
            if n in rules and n not in seen:
                seen.add(n)
                todo += [first(m) for m in rules[n]["after"]]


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


def test_the_daily_quest_lesson_waits_until_there_are_daily_quests():
    assert not TU._done(TS.D, {}, {"level": 6}) and not TU._done(TS.D, {"player_lv": 5}, {"level": 6})
    assert TU._done(TS.D, {"player_lv": 6}, {"level": 6})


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
