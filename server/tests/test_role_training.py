"""训练（261 → 517）：规则（services/role_training）和路由（modules/role）。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_ROLE, S_ROLE                  # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import role_training as T                     # noqa: E402
from server.tests.counting import Counted  # noqa: E402

SWORD, QUARTZ_ITEM = 410000, 300001
BASE, MAT, MAT2, PURPLE, FIRE, BLANK = ("role-local-%d" % i for i in (104, 204, 205, 21, 91, 1))


def role(rid, group, training=1, catalyst=0, consume=1, bonus_group=0, craft_group=0):
    return {"_id": rid, "_roleGroup": group, "_levelGroup": 1, "_rarity": 4, "_trainingGroup": training, "_catalyst": catalyst,
            "_consumeContext": consume, "_attrBonusGroup": bonus_group, "_craftGroup": craft_group, "_avatarId": 0, "_orbment": 0,
            "_weapon": 0, "_armor": 0, "_next": 0, "_upgradeRequest": 0, "_specialNext": 0, "_specialUpgradeRequest": 0,
            "_upgradeBonusChance": 0, "_specialCatalystNum": 0, "_specialCatalystRank": 0, "_specialUpgradeRoles": "",
            "_specialUpgradeMaterialRank": 0, "_faction": 0, "_disband": 0, "_avatarSwitchGroup": 0, "_modelInfo": 0}


TABLES = {
    "role": {r["_id"]: r for r in (role(104, 100, craft_group=500), role(204, 200, training=2), role(205, 200, training=2),
                                   role(21, 21, catalyst=8, bonus_group=2), role(91, 91, catalyst=2), role(1, 1, consume=0))},
    "level": {1: {"_lvMin": 1, "_lvMax": 4, "_ivalIdStart": 11}},
    "level_ival": {11: {"_xpCap": 100, "_lvAutoUpdate": True}, 12: {"_xpCap": 200, "_lvAutoUpdate": True},
                   13: {"_xpCap": 300, "_lvAutoUpdate": True}, 14: {"_xpCap": 999, "_lvAutoUpdate": True}},
    "role_training": {1: {"_group": 1, "_lv": 1, "_xp": 150, "_currency_type": 16, "_currency_amount": 40},
                      2: {"_group": 2, "_lv": 1, "_xp": 30, "_currency_type": 16, "_currency_amount": 5},
                      3: {"_group": 2, "_lv": 2, "_xp": 60, "_currency_type": 16, "_currency_amount": 8}},
    "role_consume_context": {0: {"_flags": [False] * 4}, 1: {"_flags": [True] * 4}},
    "role_attribute_bonus": {2: {"_diceCount": 1, "_attrID_1": 2, "_point_1": 1, "_attrID_2": 6, "_point_2": 1, **{"_attrID_%d" % i: 0 for i in range(3, 11)},
                                 **{"_point_%d" % i: 0 for i in range(3, 11)}}},
    "role_attribute_bonus_rule": {1: {"_attrID": 2, "_maxPoint": 99}, 2: {"_attrID": 6, "_maxPoint": 99}},
    "skill": {101: {"_id": 101, "_skillGroup": 10, "_nextLevel": 102, "_type": 0}, 102: {"_id": 102, "_skillGroup": 10, "_nextLevel": 0, "_type": 0}},
    "craft_learning": {1: {"_id": 1, "_group": 500, "_skill": 101, "_condition1": 1, "_cond1Param1": 1, "_condition2": 0, "_cond2Param1": 0,
                           "_condition3": 0, "_cond3Param1": 0}},
    "item": {SWORD: {"_class": 12, "_param1": 500001, "_setting": 14, "_storage_stack": 1},
             QUARTZ_ITEM: {"_class": 6, "_param1": 10001, "_setting": 14, "_storage_stack": 99}},
    "item_setting": {14: {"_backpack_group": 0}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def state(**extra):
    s = {"roles_owned": [104, 204, 205, 21, 91, 1], "currencies": {"16": [1000, 0]}, "items": {}, "item_slot_next": 1,
         "role_lv": {}, "orbments": {}, "equip_items": {}}
    s.update(extra)
    return s


def idle(uid, rid):
    return 0


def run(s, target, mats, behavior=idle, crafts=None, rng=None):
    return T.train(Design(), s, target, mats, behavior, crafts if crafts is not None else {"500": {"crafts": [101]}}, rng or random.Random(1))


def test_training_gives_exp_takes_the_materials_and_pays_the_mira():
    s = state(role_lv={BASE: {"lv": 1, "xp": 30}})
    r = run(s, BASE, [MAT, MAT2])
    assert (r["old_level"], r["level"], r["gained"], r["cost"]) == (1, 1, 60, {16: 10})
    assert s["role_lv"][BASE] == {"lv": 1, "xp": 90} and s["currencies"]["16"] == [990, 0]
    assert s["roles_owned"] == [104, 21, 91, 1] and r["consumed"] == [(MAT, 204), (MAT2, 205)]


def test_levels_up_and_loses_the_exp_beyond_the_cap():
    s = state(role_lv={BASE: {"lv": 3, "xp": 290}})
    r = run(s, BASE, [MAT])
    assert (r["level"], r["gained"], r["overflow"]) == (4, 30, 20) and s["role_lv"][BASE] == {"lv": 4, "xp": 0}


def test_dupes_are_consumed_one_at_a_time_and_each_has_its_own_level():
    dupe = "role-local-204#1"
    s = state(role_dupes={"204": [dupe]}, role_lv={dupe: {"lv": 2}})
    r = run(s, BASE, [dupe])
    assert r["gained"] == 60 and r["cost"] == {16: 8}                       # 复制体 2 级：按它自己的等级
    assert 204 in s["roles_owned"] and s["role_dupes"]["204"] == [] and MAT in [u for _, u, _ in T.instances(s)]


def test_failures_change_nothing():
    dupe = "role-local-204#1"
    s = state(role_dupes={"204": [dupe]}, role_locked=[MAT2])
    for target, mats, behavior in [("nobody", [MAT], idle), (BASE, [], idle), (BASE, [BASE], idle), (BASE, [MAT, MAT], idle),
                                   (BASE, [MAT, MAT2, dupe, PURPLE, FIRE, BLANK], idle), (BASE, ["role-local-999"], idle),
                                   (BASE, [MAT2], idle),                                            # 上锁
                                   (BASE, [BLANK], idle),                                           # 这类角色不能训练
                                   (BASE, [MAT], lambda uid, rid: 2 if uid == MAT else 0),          # 在编成里
                                   (BASE, [MAT], lambda uid, rid: 15 if uid == BASE else 0)]:       # 目标在遠征
        before = copy.deepcopy(s)
        with pytest.raises(T.Failed):
            run(s, target, mats, behavior)
        assert s == before
    s["currencies"]["16"] = [4, 0]
    before = copy.deepcopy(s)
    with pytest.raises(T.Failed):
        run(s, BASE, [MAT])                                                                          # 米拉不够：不扣、不做
    assert s == before


def test_a_duplicate_holding_a_team_slot_cannot_be_a_material():
    dupe = "role-local-204#1"
    s = state(role_dupes={"204": [dupe]}, deploy_uids=[dupe])
    with pytest.raises(T.Failed):
        run(s, BASE, [dupe])


def test_a_target_in_the_team_can_train_but_a_material_on_a_ship_cannot():
    assert run(state(), BASE, [MAT], lambda uid, rid: 2 if uid == BASE else 0)["gained"] == 30
    with pytest.raises(T.Failed):
        run(state(), BASE, [MAT], lambda uid, rid: 11 if uid == MAT else 0)


def test_same_character_materials_add_luck_and_upgrade_a_craft():
    dupe = "role-local-104#1"
    s = state(role_dupes={"104": [dupe]}, role_luck={BASE: 10, dupe: 7})
    r = run(s, BASE, [dupe])
    assert s["role_luck"][BASE] == 17 and r["crafts"] == [("upgrade", 101, 102)] and s["craft_swap"] == {"500": {"101": 102}}


def test_fire_cat_upgrades_a_craft_and_purple_cat_adds_attr_points():
    s = state(role_attr_bonus={BASE: {"2": 3}})
    r = run(s, BASE, [FIRE, PURPLE])
    assert r["crafts"] == [("upgrade", 101, 102)] and s["role_attr_bonus"][BASE] in ({"2": 4}, {"2": 3, "6": 1})
    assert r["bonus"] == {int(a): p for a, p in s["role_attr_bonus"][BASE].items()}


def test_materials_wearing_things_give_them_back_to_the_storage():
    s = state(equip_items={MAT: {"1": {"iid": SWORD, "slot": 7, "attr": {"enhancement": {"equipped_times": 2}}}}},
              orbments={MAT: {"master_sid": 0, "slots": {"1": 9}, "iids": {"1": QUARTZ_ITEM}}, BASE: {"slots": {"1": 10}, "iids": {"1": QUARTZ_ITEM}}},
              items={str(QUARTZ_ITEM): {"a": 1, "slot": 9, "bp": 8, "loc": 3}, "300002": {"a": 1, "slot": 10, "bp": 8, "loc": 3}})
    r = run(s, BASE, [MAT])
    assert MAT not in s["equip_items"] and MAT not in s["orbments"] and BASE in s["orbments"]          # 目标自己的石英不动
    assert any(rec["slot"] != 7 and rec.get("attr", {}).get("enhancement", {}).get("equipped_times") == 2 for rec in s["items"].values())
    assert {c[1] for c in r["changes"]} >= {9}                                                          # 石英那一格重新在倉庫出现


class Legacy:
    def __init__(self, behavior=idle):
        self.counted, self.behavior = Counted(), behavior

    def providers(self):
        return {"role_extra": lambda rid, uid, data: None, "craft_data": lambda: {"500": {"craft_group": 500, "crafts": [101]}},
                "fit_quartz": lambda: None, "capacity": lambda: (-750, 800), "deployment": lambda: N.DEFAULT_DEPLOY, "team": lambda: N.EMPTY_TEAM,
                "orbment_resync": lambda: None, "behavior": self.behavior, "level_messages": lambda: [(77, [[512], []], [["levels"]])]}


def call(session, legacy, texts):
    router = Router()
    N.register(router)
    ctx = Ctx(None, session, design=Design(), legacy=legacy.providers(), events=legacy.counted)
    return router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[N.TRAIN], []], strs=[list(texts)]))


def cmds(out):
    return [(r.index, r.u32[0][0]) for r in out]


def test_route_replies_success_then_resyncs_roles_and_levels():
    session, legacy = state(role_lv={BASE: {"lv": 1, "xp": 0}}), Legacy()
    out = call(session, legacy, [BASE + "," + MAT])
    order = cmds(out)
    assert order.index((C_ROLE, 517)) < order.index((C_ROLE, 513)) < order.index((77, 512)) and out[order.index((C_ROLE, 517))].u32[1] == (1,)
    assert session["role_lv"][BASE] == {"lv": 1, "xp": 30} and session["currencies"]["16"] == [995, 0] and 204 not in session["roles_owned"]
    assert legacy.counted == [{"train": 1}]
    sync = [r.strs[0][0] for r in out if r.index == C_ROLE and r.u32[0][0] == 513][1:]            # 第一条是片数
    roles = json.loads("".join(sync))["roles_data"]
    assert "104" in roles and "204" not in roles and "205" in roles                                 # 吃掉的不在了，没动的还在


def test_route_failure_replies_zero_and_keeps_the_session():
    session, legacy = state(role_locked=[MAT]), Legacy()
    before = copy.deepcopy(session)
    out = call(session, legacy, [BASE + "," + MAT])
    assert cmds(out) == [(C_ROLE, 517)] and out[0].u32[1] == (0,) and session == before and legacy.counted == []


def test_route_replies_zero_when_something_unexpected_blows_up():
    session, legacy = state(), Legacy(behavior=lambda uid, rid: 1 / 0)
    before = copy.deepcopy(session)
    out = call(session, legacy, [BASE + "," + MAT])
    assert cmds(out) == [(C_ROLE, 517)] and out[0].u32[1] == (0,) and session == before


def test_route_refuses_a_duplicate_that_holds_a_team_slot():
    dupe = "role-local-204#1"
    session = state(role_dupes={"204": [dupe]}, deploy_uids=[dupe])
    before = copy.deepcopy(session)
    out = call(session, Legacy(), [BASE + "," + dupe])
    assert out[0].u32[1] == (0,) and session == before


def test_training_away_a_material_clears_its_star_plate_and_kizuna_links_in_the_save():
    stone = {"a": 1, "slot": 9, "bp": 3, "attr": {"star_stone": {"insert_plate_role_uid": MAT}}}
    session = state(role_lv={BASE: {"lv": 1, "xp": 0}}, star_plates={MAT: {"_v": 2}}, items={"900": stone}, item_slot_next=10)
    out = call(session, Legacy(), [FIRE + "," + MAT])               # 修之前：星盘、星石的解除写进了副本却没写回
    reply = out[cmds(out).index((C_ROLE, 517))]
    assert reply.u32[1] == (1,)
    assert MAT not in session["star_plates"] and session["items"]["900"]["attr"]["star_stone"]["insert_plate_role_uid"] == ""


def test_a_material_tied_by_kizuna_is_refused():
    session = state(kizuna={BASE: {"members": [MAT], "scores": [1]}})
    before = copy.deepcopy(session)
    out = call(session, Legacy(), [FIRE + "," + MAT])               # 修之前：工作副本里没有 kizuna，读成空的，素材照吃
    assert out[0].u32[1] == (0,) and session == before
