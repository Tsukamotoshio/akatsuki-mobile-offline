"""剧情引擎（services/story、story_link）：点光点、剧情播完发来的触发器、打赢战斗、花费、子任务、礼物只给一次，以及三个模块的应答。手写的小表。"""
import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                            # noqa: E402
from server.core.context import Ctx                                 # noqa: E402
from server.core.dispatch import Router                             # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.ids import C_EXPLORATION, C_QUEST, C_TRIGGER, S_EXPLORATION, S_QUEST, S_TRIGGER          # noqa: E402
from server.modules import exploration, quest as quest_module, trigger as trigger_module              # noqa: E402
from server.net.rpc import Rpc                                      # noqa: E402
from server.services import currency as CUR                         # noqa: E402
from server.services import quest as Q                              # noqa: E402
from server.services import role_sync as RSY                       # noqa: E402
from server.services import story as ST                             # noqa: E402
from server.services import story_link as SL                        # noqa: E402
from server.services import trigger as TR                           # noqa: E402
from server.tests.squad import ENERGY, LEVEL                      # noqa: E402
from server.tests.test_trigger_service import BLANK                 # noqa: E402
from datetime import datetime, timezone                             # noqa: E402

GOLD = 16
ACTIONS = {"_aAvgEnabled": False, "_aAvgId": 0, "_aQuestEnabled": False, "_aQuestAtype": 0, "_aQuestId": 0, "_aQuestStep": 0,
           "_aBattleEnable": False, "_aBattleMobGroup": 0, "_aBattleScene": 0, "_cQuestEnabled": False, "_cQuestMobEnabled": False}


def at(qid, ctype, step):
    return {"_cQuestEnabled": True, "_cQuestId": qid, "_cQuestCtype": ctype, "_cQuestStatus": 3, "_cQuestStep": step}


def avg(aid):
    return {"_aAvgEnabled": True, "_aAvgId": aid}


def act(atype, qid, step=0):
    return {"_aQuestEnabled": True, "_aQuestAtype": atype, "_aQuestId": qid, "_aQuestStep": step}


FIGHT = {"_aBattleEnable": True, "_aBattleMobGroup": 1, "_aBattleScene": 1}
TRIGGERS = {
    # 任务 1：点光点播剧情 10 → 播完发 11 开始第 2 步；第 2 步是剧情战（播 12 → 13 开战），打赢完成并接第 3 步的检查剧情
    10: {**avg(100), **at(1, 3, 1)}, 11: {**at(1, 3, 1), **act(3, 1, 2)},
    12: {**avg(101), **at(1, 2, 2)}, 13: FIGHT, 14: {**avg(102), **act(3, 1, 3)},
    900: {"_aCurrEnabled": True, "_aCurrType": GOLD, "_aCurrVal": 500},
    # 任务 2：交货，花钱推进
    20: {**at(2, 3, 1), **act(1, 2), "_aCurrEnabled": True, "_aCurrType": GOLD, "_aCurrVal": -100},
    # 任务 3：打魔兽
    30: {"_cQuestMobEnabled": True, "_cQuestMobQuestId": 3, "_cQuestMob1Id": 700, "_cQuestMob1Count": 2, **avg(103)},
    # 任务 4 的第 1 步要做完子任务 41、42（各有自己的剧情）
    40: {**at(4, 3, 1), **act(3, 4, 2)}, 43: {**avg(141), **at(4, 3, 1)}, 44: {**avg(142), **at(4, 3, 1)}, 45: act(3, 41, 2), 46: act(3, 42, 2),
    47: {"_cQuestEnabled": True, "_cQuestId": 41, "_cQuestCtype": 1, "_cQuestStatus": 2, "_cQuestStep": 0, **act(2, 41)},
    48: {"_cQuestEnabled": True, "_cQuestId": 42, "_cQuestCtype": 1, "_cQuestStatus": 2, "_cQuestStep": 0, **act(2, 42)},
    49: {**avg(143), **at(4, 3, 1)},                    # 子任务都做完了播，播完发 40
    50: {"_aCurrEnabled": True, "_aCurrType": GOLD, "_aCurrVal": 7},
    60: {"_clientTriggerable": False, **act(1, 1)},
    # 任务 5：钱够了第 1 步就算做到，检查触发器给经验；接下去的剧情也要有钱才放
    80: {"_cCurrEnabled": True, "_cCurrType": GOLD, "_cCurrCmp": 1, "_cCurrVal": 50, "_aLevelXpEnabled": True, "_aLevelXpTypes": [1], "_aLevelXpVals": [100]},
    81: {**avg(104), **at(5, 3, 1), "_cCurrEnabled": True, "_cCurrType": GOLD, "_cCurrCmp": 1, "_cCurrVal": 50}, 82: {**at(5, 3, 1), **act(3, 5, 2)},
    70: {"_aRoleEnabled": True, "_aRoleID": [302, 67], "_aRoleAmount": [1, 1], "_aRoleType": [3, 0]},
}
QUESTS = {1: (1, 3, [0, 14], 900), 2: (2, 1, [], 0), 3: (16, 1, [30], 0), 4: (1, 2, [], 0), 41: (32, 2, [], 0), 42: (32, 2, [], 0), 5: (1, 2, [80], 0)}
AVGS = {100: 11, 101: 13, 104: 82, 141: 45, 142: 46, 143: 40}
ROLES = {700: (5, 1), 701: (5, 1), 702: (5, 2)}


class Design:
    def __init__(self):
        self.tables = {
            "trigger": {t: {**BLANK, **ACTIONS, "_id": t, **r} for t, r in TRIGGERS.items()},
            "quest": {q: {"_id": q, "_type": k, "_stepCount": n, "_stepTriggersOnCheck": c + [0] * (20 - len(c)), "_triggerOnQualify": 0,
                          "_triggerOnReward": r, "_expirable": False} for q, (k, n, c, r) in QUESTS.items()},
            "avg_link": {a: {"_id": a, "_trigger": AVGS.get(a, 0), "_optionAvgs": [], "_optionTriggers": []} for a in (100, 101, 102, 103, 104, 141, 142, 143)},
            "district_event": {1000 + q: {"_quest_id": q, "_step_npc_enabled": 1, "_step_npc_closed": 9} for q in (1, 2, 3, 5, 41, 42)} | {7: {"_quest_id": 1, "_npc_icon": 515, "_map_id": 100, "_step_npc_enabled": 0, "_step_npc_closed": 0}},
            "world_event": {1: {"_questID": 1, "_stepNpcEnabled": 0, "_stepNpcClosed": 0, "_actionTime": 1},
                            2: {"_questID": 4, "_stepNpcEnabled": 1, "_stepNpcClosed": 2, "_actionTime": 2}}, "giftbox": {}, "itemdrop": {}, "role": {r: {"_modelInfo": m, "_element": e} for r, (m, e) in ROLES.items()},
            "energy": ENERGY, **LEVEL}
        self.story_links = SL.Links(self, {"after": {}, "scenes": {}})

    def table(self, name):
        return self.tables[name]

    def row(self, name, rid):
        return self.tables[name].get(rid)


D = Design()


def ctx(session, **legacy):
    """story_battle：要开战时调 fn(触发器)，不真开。"""
    battle = legacy.pop("story_battle", None)
    given = {"skip_quests": lambda: frozenset(), **legacy}
    out = Ctx(FixedClock(datetime(2026, 12, 23, tzinfo=timezone.utc)), session, design=D, legacy=given)

    def timer(seconds, fn, key, always):
        with patch.object(ST.BF, "open_story", lambda ctx, tid: battle(tid)):
            fn(out)
    out.timer = timer if battle else None
    return out


def play(session, ask, *args, **legacy):
    """返回 [(任务消息或触发器, 参数…)]。"""
    c = ctx(session, **legacy)
    ST.play(c, ask, *args)
    c.commit()
    c.run_later()
    return [(r.u32[0][0], *r.u32[1]) for r in c.out if r.index in (C_QUEST, C_TRIGGER)]


def state(session, qid):
    q = session["quests"][str(qid)]
    return q["status"], q["completed_step"], q["pending_step"]


def test_a_story_quest_from_accept_to_reward():
    s = {}
    assert play(s, "accept", 1) == [(513, 1), (530, 1, 1)]
    assert play(s, "click", 1) == [(512, 1, 10)] and state(s, 1) == (3, 1, 0)                     # 只播剧情，任务不动
    assert play(s, "client_trigger", 11) == [(512, 1, 11), (528, 1, 2)]
    assert play(s, "click", 1) == [(512, 1, 12)]                                                  # 有战斗的步骤点了不算完成
    opened = []
    assert play(s, "client_trigger", 13, story_battle=lambda t: opened.append(t)) == [(512, 1, 13)] and opened == [13]
    assert play(s, "won", 13) == [(530, 1, 2), (512, 1, 14), (528, 1, 3), (530, 1, 3)]
    assert play(s, "won", 13) == []                                                               # 已经过去的步骤，再赢一次没有事
    assert play(s, "report", 1) == [(514, 1)] and state(s, 1) == (4, 3, 0) and CUR.get(s, GOLD) == 500


def test_client_triggers_are_checked_and_never_pull_a_quest_back():
    s = {}
    play(s, "accept", 1)
    for tid in (12, 60, 999):                                                                     # 不在这一步、客户端不能发、表里没有
        with pytest.raises(ST.Refused):
            play(s, "client_trigger", tid)
    play(s, "client_trigger", 11)
    play(s, "won", 13)
    play(s, "force_step", 1, 2)
    assert state(s, 1) == (3, 3, 0)


def test_a_role_joining_in_the_story_is_synced_in_the_team(monkeypatch):
    s, synced = {}, []
    monkeypatch.setattr(RSY, "fit", lambda design, now: None)
    monkeypatch.setattr(RSY, "messages", lambda design, now, orbments: synced.append(list(now["deploy"])) or [])
    monkeypatch.setattr(RSY.LV, "messages", lambda design, now: [])
    play(s, "client_trigger", 70)
    assert s["roles_owned"] == [201, 302, 67] and synced == [[201, 302]]                                                          # 同步时读到的已经是编进新角色的队伍


def test_a_scene_waiting_for_its_condition_is_not_skipped():
    s = {"quests": {"5": {"id": 5, "status": 3, "completed_step": 1, "pending_step": 0, "pending_step_data": {}}}}
    assert play(s, "click", 5) == [] and state(s, 5) == (3, 1, 0)                                 # 有剧情但还放不了：不能直接推进
    play(s, "server_trigger", 900)
    assert play(s, "click", 5) == [(512, 1, 81)]


def test_engine_twice_in_one_request_settles_once(monkeypatch):
    s = {}
    play(s, "server_trigger", 900)
    s["quests"] = {"5": {"id": 5, "status": 3, "completed_step": 0, "pending_step": 1, "pending_step_data": {}}}
    monkeypatch.setattr(exploration.SH, "open_trigger", lambda design, row: 50)
    out = call(s, S_EXPLORATION, 32, 5555)
    assert (s["player_lv"], s["player_xp"]) == (1, 100) and out.count((C_QUEST, [530], [5, 1])) == 1


def test_old_saves():
    s = {"quests": {"5": {"id": 5, "status": 3, "completed_step": 1, "pending_step": 2, "pending_step_data": {}}}, ST.GIVEN: ["50:3001"]}
    assert play(s, "refresh") == [(530, 5, 2)] and state(s, 5) == (3, 2, 0)                      # 旧实现停在没有检查触发器的步骤上
    assert play(s, "client_trigger", 50) == [(512, 1, 50)] and CUR.get(s, GOLD) == 0             # 旧格式的「给过了」
    s = {"quests": {"5": {"id": 5, "status": 3, "completed_step": 0, "pending_step": 1, "pending_step_data": {}}}}
    play(s, "server_trigger", 900)
    call(s, S_QUEST, 256, 0)
    assert "42999" in s["quests"]


def test_costs_refuse_the_whole_request():
    s = {"currencies": {str(GOLD): [50, 0]}}
    play(s, "accept", 2)
    before = repr(s)
    with pytest.raises(ST.Refused):
        play(s, "click", 2)
    assert repr(s) == before
    CUR.grant(s, GOLD, 60)
    play(s, "click", 2)
    assert state(s, 2)[0] == Q.COMPLETED and CUR.get(s, GOLD) == 10


def test_kills_count_the_same_kind_and_finish_the_step_back_in_town():
    s = {}
    play(s, "accept", 3)
    assert play(s, "killed", {702: 5}) == [] and play(s, "killed", {701: 1}) == [(529, 3)]        # 模型和属性都一样才算同一种
    assert play(s, "refresh") == []
    play(s, "killed", {700: 1})
    assert state(s, 3) == (3, 0, 1)
    assert play(s, "refresh") == [(530, 3, 1), (512, 1, 30)]


def test_the_spot_of_a_hunting_step_opens_its_battle(monkeypatch):
    """557：点光点直接开战，打倒要数的魔兽、打赢以后这一步完成。"""
    monkeypatch.setattr(D, "story_links", SL.Links(D, {"after": {}, "scenes": {"3,2,1": [13]}}))
    s, opened = {}, []
    play(s, "accept", 3)
    fight = {"story_battle": lambda t: opened.append(t) or []}
    play(s, "click", 3, **fight)
    play(s, "click", 3, **fight)                                                                  # 输了可以再点
    assert opened == [13, 13] and state(s, 3) == (3, 0, 1)
    play(s, "killed", {700: 2})
    play(s, "won", 13)
    assert state(s, 3)[:2] == (3, 1)


def test_sub_quests_come_with_the_step_and_push_the_parent_on():
    s = {}
    play(s, "accept", 4)
    assert state(s, 41) == state(s, 42) == (3, 1, 0)
    assert play(s, "click", 41)[-1] == (512, 1, 43)
    play(s, "client_trigger", 45)
    assert state(s, 41) == (3, 2, 0) and state(s, 4) == (3, 1, 0)
    assert play(s, "client_trigger", 46)[-1] == (512, 1, 49) and state(s, 4) == (3, 1, 0)           # 进城的光点不算光点，直接播
    assert play(s, "refresh") == []                                                               # 还没播完，不重播
    s.pop("_story_pushed")
    assert play(s, "click", 4) == [(512, 1, 49)] and play(s, "refresh") == []                     # 重新登录后从世界地图点光点进城，只播一遍
    play(s, "client_trigger", 40)
    assert state(s, 4) == (3, 2, 0)
    s = {}
    play(s, "accept", 4)
    play(s, "abort", 4)
    assert s["quests"] == {}                                                                      # 放弃父任务，没做的子任务一起没了


def test_loose_gifts_are_given_once_and_skipped_quests_finish_on_accept():
    s = {}
    for _ in range(2):
        assert play(s, "client_trigger", 50) == [(512, 1, 50)]
    assert CUR.get(s, GOLD) == 7
    play(s, "force_accept", 41, skip_quests=lambda: {41})
    assert state(s, 41)[0] == Q.COMPLETED


def test_rules_file_only_names_known_shapes():
    links = SL.Links.__new__(SL.Links)
    assert SL._flat([[1, [2, 3]], [4]]) == [1, 2, 3, 4]
    import json
    with open(SL.RULES_PATH, encoding="utf-8") as f:
        rules = json.load(f)
    assert set(rules) == {"_说明", "after", "scenes"} and all(len(k.split(",")) == 3 for k in rules["scenes"]) and links


def call(session, index, cmd, arg, **legacy):
    router = Router()
    for m in (quest_module, trigger_module, exploration):
        m.register(router)
    c = ctx(session, **legacy)
    out = router.dispatch(c, Rpc.make(index, [[cmd], [arg]], (), (), ()))
    c.run_later()
    return [(r.index, *map(list, r.u32)) for r in out]


def test_routes_reply_first_and_refuse_with_the_client_codes(monkeypatch):
    s = {}
    assert call(s, S_QUEST, 258, 1) == [(C_QUEST, [65535], [17])] and call(s, S_QUEST, 257, 99) == [(C_QUEST, [65535], [16])]
    assert call(s, S_QUEST, 257, 1)[0] == (C_QUEST, [513], [1]) and call(s, S_QUEST, 257, 1) == [(C_QUEST, [65535], [16])]
    assert call(s, S_TRIGGER, 256, 12) == [(C_TRIGGER, [512], [0, 12])]
    assert call(s, S_EXPLORATION, 32, 1001) == [(C_EXPLORATION, [4], [1]), (C_TRIGGER, [512], [1, 10])]
    assert call(s, S_EXPLORATION, 32, 1003) == [(C_EXPLORATION, [4], [0])]                        # 任务没接
    with monkeypatch.context() as shop:
        shop.setattr(exploration.SH, "open_trigger", lambda design, row: 50)
        assert call(s, S_EXPLORATION, 32, 5555)[:2] == [(C_EXPLORATION, [4], [1]), (C_TRIGGER, [512], [1, 50])]
    assert call(s, S_EXPLORATION, 32, 7) == [(C_EXPLORATION, [4], [1]), (C_EXPLORATION, [6], [100])]      # 出航，不演任务 1 的剧情
    assert call(s, S_EXPLORATION, 128, 1) == [(C_EXPLORATION, [7], [1]), (C_TRIGGER, [512], [1, 10])]
    assert call({**s, "story_battle_clearing": 13}, S_EXPLORATION, 32, 1001) == [(C_EXPLORATION, [4], [0])]


def test_after_story_quests_open_once_the_main_story_is_over():
    class Rows:
        def row(self, name, qid):
            return {"_expirable": True, "_dateStart": "202401010600", "_dateEnd": "202402010600", "_dateTimeZone": 9}
    now = datetime(2026, 12, 23, tzinfo=timezone.utc).timestamp()
    assert Q.closed(Rows(), {}, 48081, now)
    s = {"quests": {"932": {"status": TR.COMPLETED}}}
    assert not Q.closed(Rows(), s, 48081, now) and Q.closed(Rows(), s, 5, now) and len(Q.date_overrides(Rows(), s["quests"])) == 8


def test_the_rest_hears_when_a_quest_moved(monkeypatch):
    s, heard, counted, events = {}, [], [], Events()
    quest_module.subscribe(events)
    events.on("quests_moved", lambda ctx, finished: heard.append(list(finished)))
    events.on("count", lambda ctx, what: counted.append(what))
    monkeypatch.setattr(quest_module.CT, "sync_rpcs", lambda ctx: [(C_EXPLORATION, [[3], []], [])])

    def go(ask, *args):
        timers, c = [], ctx(s)
        c.events, c.timer = events, lambda seconds, fn, key, always: timers.append((seconds, fn))
        ST.play(c, ask, *args)
        c.commit()
        c.run_later()
        for seconds, fn in timers:
            if not seconds:                                        # 能去的城市重发一次
                later = ctx(s)
                fn(later)
                later.commit()
                heard.append([m.u32[0] for m in later.out])
    go("accept", 1)
    assert heard == [[], [(3,)]]
    go("click", 1)                                                 # 只播剧情
    assert len(heard) == 2
    go("client_trigger", 11)                                       # 到了下一步
    assert len(heard) == 4 and not counted
    monkeypatch.setitem(D.row("quest", 1), "_type", Q.DAILY)
    go("force_finish", 1)
    assert [1] in heard and counted == [{"daily_quest": 1}]


def test_a_failing_listener_does_not_stop_the_quest():
    s, events = {}, Events()
    events.on("quests_moved", lambda ctx, finished: 1 / 0)
    c = ctx(s)
    c.events = events
    ST.play(c, "accept", 1)
    c.commit()
    assert s["quests"]
