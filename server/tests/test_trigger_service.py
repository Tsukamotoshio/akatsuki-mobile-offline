"""触发器的规则（services/trigger.py）：各条件组、任务状态、失败时改走的触发器、服务器侧动作的顺序。手写的小表。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import trigger as T                            # noqa: E402

BLANK = {"_clientTriggerable": True, "_triggerFailTriggerId": 0,
         "_cQuestId": 0, "_cQuestCtype": 0, "_cQuestStatus": 0, "_cQuestStep": 0,
         "_cQuestMobQuestId": 0, "_cQuestMob1Id": 0, "_cQuestMob1Count": 0, "_cQuestMob2Id": 0, "_cQuestMob2Count": 0,
         "_cQuestMob3Id": 0, "_cQuestMob3Count": 0,
         "_cTriggerCtype": 0, "_cTrigger1Id": 0, "_cTrigger2Id": 0, "_cTrigger3Id": 0,
         "_cLevelLv1Type": 0, "_cLevelLv1Cmp": 0, "_cLevelLv1Val": 0, "_cLevelLv2Type": 0, "_cLevelLv2Cmp": 0, "_cLevelLv2Val": 0,
         "_cItem1Backpack": 0, "_cItem1Id": 0, "_cItem1Cmp": 0, "_cItem1Val": 0, "_cItem2Backpack": 0, "_cItem2Id": 0,
         "_cItem2Cmp": 0, "_cItem2Val": 0, "_cItem3Backpack": 0, "_cItem3Id": 0, "_cItem3Cmp": 0, "_cItem3Val": 0,
         "_aItem1Id": 0, "_aItem1Val": 0, "_aItem2Id": 0, "_aItem2Val": 0, "_aItem3Id": 0, "_aItem3Val": 0,
         "_aItem4Id": 0, "_aItem4Val": 0, "_aItem5Id": 0, "_aItem5Val": 0}


class Design:
    def __init__(self, triggers, quests=None):
        self.tables = {"trigger": {i: dict(BLANK, _id=i, **r) for i, r in triggers.items()},
                       "quest": {i: {"_id": i, "_triggerOnQualify": q} for i, q in (quests or {}).items()}}

    def table(self, name):
        return self.tables[name]

    def row(self, name, rid):
        return self.tables[name].get(rid)


class View:
    platform = 0

    def __init__(self, quests=None, items=None, currencies=None, levels=None, ap=0, closed=()):
        self.quests, self.items, self.currencies = quests or {}, items or {}, currencies or {}
        self.levels, self.ap, self.closed = levels or {}, ap, closed

    def currency(self, t):
        return self.currencies.get(t, 0)

    def energy(self):
        return self.ap

    def item_count(self, item, backpack):
        return self.items.get((item, backpack), 0)

    def level(self, t):
        return self.levels.get(t)

    def quest(self, qid):
        return self.quests.get(qid)

    def quest_closed(self, qid):
        return qid in self.closed


def cquest(qid, ctype, status=0, step=0):
    return {"_cQuestEnabled": True, "_cQuestId": qid, "_cQuestCtype": ctype, "_cQuestStatus": status, "_cQuestStep": step}


def pending(step=0, done=0, **more):
    return dict({"status": T.PENDING, "pending_step": step, "completed_step": done}, **more)


def test_a_trigger_without_conditions_passes_and_a_missing_one_fails():
    d = Design({1: {}, 2: {"_cQuestEnabled": False, "_cQuestId": 5, "_cQuestCtype": 1, "_cQuestStatus": 4}})
    assert T.check(d, 1, View()) and T.check(d, 2, View()) and not T.check(d, 99, View())       # 开关没开的组不看


def test_quest_status_and_the_status_condition():
    d = Design({10: cquest(1, 1, T.COMPLETED), 11: cquest(2, 1, T.STARTABLE), 12: cquest(2, 1, T.UNSTARTABLE),
                13: cquest(77, 1, T.NONE), 14: cquest(2, 1, T.NONE), 15: cquest(1, 1, T.PENDING)},
               quests={1: 0, 2: 10, 3: 12})
    new, done = View(), View({1: {"status": T.COMPLETED}})
    assert T.quest_status(d, new, 1) == T.STARTABLE and T.quest_status(d, new, 77) == T.NONE
    assert T.quest_status(d, new, 2) == T.UNSTARTABLE and T.quest_status(d, done, 2) == T.STARTABLE     # 接取条件：任务 1 完成
    assert T.quest_status(d, View(closed={1}), 1) == T.UNSTARTABLE                                      # 不在期限内
    assert T.quest_status(d, View({1: pending()}, closed={1}), 1) == T.PENDING                          # 存档里有的以存档为准
    assert T.quest_status(d, done, 3) == T.UNSTARTABLE and T.quest_status(d, new, 3) == T.STARTABLE     # 条件套条件
    assert not T.check(d, 10, new) and T.check(d, 10, done) and not T.check(d, 15, done)
    assert T.check(d, 11, done) and not T.check(d, 11, new) and T.check(d, 12, new)
    assert T.check(d, 13, new) and not T.check(d, 14, new)          # 「无」只对表里也没有的任务成立


def test_quest_step_conditions():
    d = Design({2: cquest(1, 2, step=3), 3: cquest(1, 3, step=2), 4: cquest(1, 4, step=2)})
    at3, between, early = View({1: pending(3, 2)}), View({1: pending(0, 2)}), View({1: pending(1, 0)})
    done = View({1: {"status": T.COMPLETED, "pending_step": 3, "completed_step": 2}})
    assert [T.check(d, 2, v) for v in (at3, between, early, done, View())] == [True, False, False, False, False]
    assert [T.check(d, 3, v) for v in (at3, between, early, done, View())] == [False, True, False, False, False]
    assert [T.check(d, 4, v) for v in (at3, between, early, done, View())] == [True, True, False, True, False]
    assert T.check(d, 4, View({1: pending(0, 3)})) and not T.check(d, 3, View({1: pending(0, 3)}))     # 4 是「完成过」，3 是「正好」
    zero = Design({2: cquest(1, 2, step=0), 3: cquest(1, 3, step=0)})
    assert not T.check(zero, 2, between)                            # 没有当前步骤：不算「当前是第 0 步」
    assert not T.check(zero, 3, done) and T.check(zero, 3, View({1: pending(0, 0)}))    # 要在进行中


def test_quest_mob_counts_need_a_pending_step():
    d = Design({1: {"_cQuestMobEnabled": True, "_cQuestMobQuestId": 8, "_cQuestMob1Id": 50, "_cQuestMob1Count": 2,
                    "_cQuestMob3Id": 60, "_cQuestMob3Count": 1}})
    assert T.check(d, 1, View({8: pending(1, killed_mobs={50: 2, 60: 5})}))
    assert not T.check(d, 1, View({8: pending(1, killed_mobs={50: 2})}))
    assert not T.check(d, 1, View({8: pending(0, 1, killed_mobs={50: 2, 60: 5})})) and not T.check(d, 1, View())


def test_trigger_combinations():
    sub = {1: cquest(1, 1, T.COMPLETED), 2: cquest(2, 1, T.COMPLETED)}
    combo = lambda ctype: {"_cTriggerEnabled": True, "_cTriggerCtype": ctype, "_cTrigger1Id": 1, "_cTrigger3Id": 2}
    d = Design({**sub, 11: combo(1), 12: combo(2), 13: combo(3), 14: combo(4)})
    views = [View(), View({1: {"status": T.COMPLETED}}), View({1: {"status": T.COMPLETED}, 2: {"status": T.COMPLETED}})]
    assert [T.check(d, 11, v) for v in views] == [False, False, True]
    assert [T.check(d, 12, v) for v in views] == [True, False, False]
    assert [T.check(d, 13, v) for v in views] == [False, True, True]
    assert [T.check(d, 14, v) for v in views] == [False, False, False]         # 客户端里这一种永远是假


def test_comparisons_on_level_item_currency_energy_platform():
    d = Design({1: {"_cLevelLvEnabled": True, "_cLevelLv1Type": 1, "_cLevelLv1Cmp": 1, "_cLevelLv1Val": 10,
                    "_cLevelLv2Type": 1, "_cLevelLv2Cmp": 2, "_cLevelLv2Val": 20},
                2: {"_cItemEnabled": True, "_cItem1Id": 7, "_cItem1Cmp": 1, "_cItem1Val": 3,
                    "_cItem2Backpack": 2, "_cItem2Id": 8, "_cItem2Cmp": 2, "_cItem2Val": 1},
                3: {"_cCurrEnabled": True, "_cCurrType": 32, "_cCurrCmp": 4, "_cCurrVal": 5},
                4: {"_cEnergyEnabled": True, "_cEnergyCmp": 3, "_cEnergyVal": 40},
                5: {"_cPlatformEnabled": True, "_cPlatformType": 16, "_cPlatformCmp": 3},
                6: {"_cLevelXpEnabled": True, "_cLevelXpType": 16, "_cLevelXpCmp": 1, "_cLevelXpVal": 100},
                7: {"_cFunctionActiveEnabled": True, "_cFunctionActive": False},
                8: {"_cFunctionActiveEnabled": True, "_cFunctionActive": True},
                9: {"_cLevelLvEnabled": True, "_cLevelLv1Type": 1, "_cLevelLv1Cmp": 1, "_cLevelLv1Val": 10},
                10: {"_cPlatformEnabled": True, "_cPlatformType": 16, "_cPlatformCmp": 4}})
    lv = lambda n: View(levels={1: (n, 0)})
    assert [T.check(d, 1, lv(n)) for n in (9, 10, 19, 20)] == [False, True, True, False] and not T.check(d, 1, View())
    assert T.check(d, 2, View(items={(7, 0): 3})) and not T.check(d, 2, View(items={(7, 0): 2}))
    assert not T.check(d, 2, View(items={(7, 0): 3, (8, 2): 1})) and T.check(d, 2, View(items={(7, 0): 3, (8, 0): 9}))
    assert T.check(d, 9, lv(10)) and T.check(d, 9, lv(99)) and not T.check(d, 9, lv(9))     # 第二格没填：不看
    assert T.check(d, 3, View()) and not T.check(d, 3, View(currencies={32: 5})) and T.check(d, 3, View(currencies={32: 6}))
    assert T.check(d, 4, View(ap=40)) and not T.check(d, 4, View(ap=41))
    other, same = View(), View()
    other.platform, same.platform = 32, 16
    assert T.check(d, 5, View()) and not T.check(d, 5, other) and T.check(d, 5, same)       # 平台 0 恒满足
    assert T.check(d, 10, View()) and T.check(d, 10, other) and not T.check(d, 10, same)
    assert T.check(d, 6, View(levels={16: (1, 100)})) and not T.check(d, 6, View(levels={16: (9, 99)}))
    assert not T.check(d, 7, View()) and T.check(d, 8, View())


def test_resolve_checks_who_may_fire_and_falls_back():
    d = Design({1: {}, 2: {"_clientTriggerable": False}, 3: dict(cquest(1, 1, T.COMPLETED), _triggerFailTriggerId=1),
                4: cquest(1, 1, T.COMPLETED)})
    v = View()
    assert T.resolve(d, 1, v) == 1 and T.resolve(d, 2, v) is None and T.resolve(d, 2, v, from_client=False) == 2
    assert T.resolve(d, 3, v) == 1 and T.resolve(d, 4, v) is None and T.resolve(d, 99, v) is None
    assert T.resolve(d, 3, View({1: {"status": T.COMPLETED}})) == 3


def test_server_actions_put_costs_first_and_leave_client_groups_out():
    d = Design({1: {"_aQuestEnabled": True, "_aQuestAtype": 2, "_aQuestId": 30, "_aQuestStep": 0,
                    "_aGiftboxEnabled": True, "_aGiftboxId": 500, "_aAvgEnabled": True, "_aAvgId": 9,
                    "_aItemEnabled": True, "_aItem1Id": 7, "_aItem1Val": 1, "_aItem4Id": 8, "_aItem4Val": -2,
                    "_aCurrEnabled": True, "_aCurrType": 16, "_aCurrVal": 100, "_aEnergyEnabled": True, "_aEnergyVal": -5,
                    "_aLevelXpEnabled": True, "_aLevelXpTypes": [1, 0, 16], "_aLevelXpVals": [40, 99, 5],
                    "_aRoleEnabled": True, "_aRoleID": [402, 0], "_aRoleAmount": [1, 1], "_aRoleType": [3, 0],
                    "_aBattleEnable": True, "_aBattleMobGroup": 60007, "_aBattleScene": 3},
                2: {"_aEnergyEnabled": True, "_aEnergyVal": -5, "_aGiftboxEnabled": True, "_aGiftboxId": 0,
                    "_aQuestEnabled": False, "_aQuestAtype": 1, "_aQuestId": 1, "_aQuestStep": 0}})
    assert T.server_actions(d, 1) == [("energy", -5), ("item", 8, -2), ("currency", 16, 100), ("item", 7, 1), ("level_xp", 1, 40),
                                     ("level_xp", 16, 5), ("giftbox", 500), ("role", 402, 1, 3), ("quest", 2, 30, 0),
                                     ("battle", 60007, 3)]
    assert T.server_actions(d, 2) == [("energy", -5)] and T.server_actions(d, 99) == []


def test_unknown_groups_reports_enabled_columns_nobody_handles():
    d = Design({1: {"_aAvgEnabled": True, "_cQuestEnabled": False, "_aBattleEnable": True, "_aBattleMobGroup": 1, "_aBattleScene": 1},
                2: {"_aNotificationEnabled": True}, 3: {"_cDgnRankEnabled": True}, 4: {"_aLevelLvEnabled": False},
                5: {"_aDgnEnable": True}})
    assert T.unknown_groups(d) == ["_aDgnEnable", "_aNotificationEnabled", "_cDgnRankEnabled"]
