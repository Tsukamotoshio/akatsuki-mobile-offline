"""强化返还（274 → 566）和强化继承（273 → 530）。不依赖游戏数据，表是假的。"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_ROLE, S_ROLE                              # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import role_power as P                        # noqa: E402
from server.services import team as TM                             # noqa: E402
from server.services import role_training as T                     # noqa: E402
from server.services.role_data import instances                    # noqa: E402
from server.tests.ship import aboard                               # noqa: E402
from server.tests.test_role_training import Design as Base, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

ORE = 700
TABLES = copy.deepcopy(BASE_TABLES)
# 角色组 100：105 = ★5 基础形态，106 / 107 = ★6 的第 1 / 2 个形态；角色组 200：205 / 206 同理
for group in (100, 200):
    for form, rarity in ((5, 5), (6, 6), (7, 6)):
        TABLES["role"][group + form] = dict(role(group + form, group), _rarity=rarity, _returnType=1 if group == 100 else 1, _nonRegular=False,
                                           _element=1, _craftGroup=0, _levelGroup=1)
TABLES["role"][302] = dict(role(302, 300), _rarity=6, _returnType=0, _nonRegular=False, _element=1)
TABLES["role"][406] = dict(role(406, 400), _rarity=6, _returnType=-1, _nonRegular=False, _element=1)
TABLES["level"][1] = {"_lvMin": 1, "_lvMax": 40, "_ivalIdStart": 11}
TABLES["role_attribute_bonus"].update({2: dict(TABLES["role_attribute_bonus"][2]), 3: dict(TABLES["role_attribute_bonus"][2], _attrID_1=4)})
TABLES["role_attribute_bonus_rule"] = {1: {"_attrID": 2, "_maxPoint": 99}}
TABLES.setdefault("cost", {}).update({40000: {"_currType": [1], "_currAmount": [800], "_itemId": [], "_itemAmount": []},
                       40001: {"_currType": [1], "_currAmount": [1000], "_itemId": [], "_itemAmount": []},
                       40002: {"_currType": [1], "_currAmount": [3000], "_itemId": [], "_itemAmount": []}})
TABLES["giftbox"] = {100010050: {"_typeData": [2], "_pidData": [ORE], "_amountData": [5], "_id": 100010050},      # ★6 等级 20 的退回
                     100010101: {"_typeData": [1], "_pidData": [16], "_amountData": [100], "_id": 100010101}}    # ★6 形态 7、returnType 1 的觉醒退回
TABLES["itemdrop"] = {}
TABLES["item"][ORE] = {"_class": 3, "_setting": 14, "_storage_stack": 999}
TABLES["orbment"] = {}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


U107, U207 = "role-local-107", "role-local-207"


def setup(**extra):
    s = state(roles_owned=[107, 207, 302, 406, 106], currencies={"1": [5000, 0], "16": [0, 0]}, role_lv={U107: {"lv": 20, "xp": 5}, U207: {"lv": 35, "xp": 9}})
    s.update(extra)
    return s


def test_return_resets_the_role_and_pays_the_gifts():
    s = setup(role_attr_bonus={U107: {"2": 3}}, equip_lv={"107": [4, 4]}, role_dupes={}, role_avatars={U107: {"9002": 3}, U207: {"9005": 1}})
    r = P.role_return(Design(), s, U107, {})
    assert (r["old_id"], r["id"]) == (107, 105) and s["role_lv"][U107] == {"lv": 1, "xp": 0} and (105, U107) in [(rid, u) for _, u, rid in instances(s)]
    assert s["currencies"]["1"] == [4200, 0] and s["currencies"]["16"] == [100, 0]                  # 800 BC 费用；觉醒退回的米拉礼物盒
    assert U107 not in s["role_attr_bonus"] and "107" not in s["equip_lv"] and s["role_avatars"] == {U107: {}, U207: {"9005": 1}}
    assert sum(rec["a"] for rec in s["items"].values()) == 5                                          # 等级退回的礼物盒：5 个 ORE
    assert s["roles_owned"].count(105) == 1 and 107 not in s["roles_owned"]


def test_return_refusals_change_nothing():
    base = setup(role_locked=["role-local-207"], deploy=[106], deploy_uids=["role-local-106"], airship=aboard(U107))
    for uid in ("nobody", "role-local-406", "role-local-207", "role-local-106", U107):
        s = copy.deepcopy(base)
        with pytest.raises(T.Failed):
            P.role_return(Design(), s, uid, {})
        assert s == base
    s = setup(currencies={"1": [799, 0]})
    with pytest.raises(T.Failed):
        P.role_return(Design(), s, U107, {})
    assert s["currencies"]["1"] == [799, 0]


def test_inherit_swaps_forms_levels_proficiency_and_potential():
    s = setup(roles_owned=[106, 207], role_lv={"role-local-106": {"lv": 3, "xp": 1}, U207: {"lv": 35, "xp": 9}},
              role_attr_bonus={"role-local-106": {"2": 4}}, equip_lv={"106": [1, 1], "207": [8, 8]})
    r = P.inherit(Design(), s, "role-local-106", U207)
    assert r["ids"] == [107, 206] and s["currencies"]["1"] == [2000, 0]                            # 返还类型 1：基础角色付 3000 BC（cost 40002）
    assert s["role_lv"]["role-local-106"] == {"lv": 35, "xp": 9} and s["role_lv"][U207] == {"lv": 3, "xp": 1}
    assert s["role_attr_bonus"] == {U207: {"2": 4}} and s["equip_lv"] == {"107": [8, 8], "206": [1, 1]}
    assert sorted((rid, u) for _, u, rid in instances(s)) == [(107, "role-local-106"), (206, U207)]


def test_inherit_clears_kizuna_and_refuses_bad_pairs():
    s = setup(roles_owned=[106, 207], kizuna={"role-local-106": {"members": ["x"], "scores": [1]}, "other": {"members": [U207, "y"], "scores": [2, 3]}})
    P.inherit(Design(), s, "role-local-106", U207)
    assert s["kizuna"] == {"other": {"members": ["y"], "scores": [3]}}
    base = setup(roles_owned=[106, 207, 302, 406])
    for a, b in [("role-local-106", "role-local-106"), ("role-local-106", "nobody"), ("role-local-106", "role-local-302"), ("role-local-106", "role-local-406")]:
        t = copy.deepcopy(base)
        before = copy.deepcopy(t)
        with pytest.raises(T.Failed):
            P.inherit(Design(), t, a, b)
        assert t == before
    poor = setup(roles_owned=[106, 207], currencies={"1": [999, 0]})
    with pytest.raises(T.Failed):
        P.inherit(Design(), poor, "role-local-106", U207)
    assert poor["currencies"]["1"] == [999, 0]


def test_locked_or_away_roles_can_inherit_and_stay_where_they_are():
    ship = aboard("role-local-106", away=True)
    s = setup(roles_owned=[106, 207], role_locked=[U207], airship=copy.deepcopy(ship))
    assert P.inherit(Design(), s, "role-local-106", U207)["ids"] == [107, 206]
    assert s["airship"] == ship and s["role_locked"] == [U207]


def test_inherit_leaves_everyone_their_own_costumes(monkeypatch):
    monkeypatch.setitem(TABLES, "role", {i: {**row, "_avatarId": i // 100 * 1000} for i, row in TABLES["role"].items()})
    s = setup(roles_owned=[106, 207], role_avatars={"role-local-106": {"1002": 3}, U207: {}})
    P.inherit(Design(), s, "role-local-106", U207)
    assert s["role_avatars"] == {"role-local-106": {"1002": 3, "1000": 0}, U207: {"2000": 0}}


def test_inherit_with_the_same_form_swaps_the_rest():
    s = setup(roles_owned=[106, 206], role_lv={"role-local-106": {"lv": 40}, "role-local-206": {"lv": 1}}, equip_lv={"106": [8, 8], "206": [1, 1]})
    assert P.inherit(Design(), s, "role-local-106", "role-local-206")["ids"] == [106, 206]
    assert s["role_lv"]["role-local-106"]["lv"] == 1 and s["role_lv"]["role-local-206"]["lv"] == 40 and s["equip_lv"] == {"106": [1, 1], "206": [8, 8]}


@pytest.mark.parametrize("owned,deploy,pair", [([106, 107], [106, 107], ("role-local-106", U107)), ([106, 107, 207], [106], ("role-local-106", U207)),
                                               ([201, 106], None, ("role-local-201", "role-local-106"))])
def test_inherit_keeps_the_same_people_in_the_lineup(owned, deploy, pair):
    """剧情加入的、老存档的编成只有角色 id 没有 uid；没存过编成的是初始角色。"""
    s = setup(roles_owned=owned)
    if deploy:
        s["deploy"] = deploy
    TABLES["role"].setdefault(201, dict(TABLES["role"][206], _id=201))
    TABLES["role"].setdefault(101, dict(TABLES["role"][106], _id=101))
    before = TM.main_uids(s)
    P.inherit(Design(), s, *pair)
    assert before[0] and TM.main_uids(s) == before


def call(session, cmd, texts):
    router = Router()
    N.register(router)
    ctx = Ctx(None, session, design=Design())
    return router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[cmd], []], strs=[list(texts)]))


def test_routes_reply_and_resync():
    session = setup()
    out = call(session, N.RETURN, [U107])
    order = cmds(out)
    assert order.index((C_ROLE, 566)) > order.index((C_ROLE, 513)) and out[order.index((C_ROLE, 566))].u32[1] == (1,)
    session = setup(roles_owned=[106, 207], role_lv={"role-local-106": {"lv": 3}, U207: {"lv": 35}})
    out = call(session, N.INHERIT, ["role-local-106," + U207])
    assert cmds(out)[-1] == (C_ROLE, 530) and (C_ROLE, 513) in cmds(out)
    before = copy.deepcopy(session)
    out = call(session, N.INHERIT, ["nobody," + U207])
    assert [r.u32 for r in out] == [((530,), (7102,)), ((530,), ())] and session == before             # 先弹提示，再让界面结束 Loading
    assert call(session, N.RETURN, ["nobody"])[0].u32[1] == (0,) and session == before


def test_inherit_between_two_forms_of_the_same_role_group_keeps_both_instances():
    s = setup(roles_owned=[106, 107], role_lv={"role-local-106": {"lv": 3}, U107: {"lv": 30}}, equip_lv={"106": [1, 1], "107": [5, 5]})
    r = P.inherit(Design(), s, "role-local-106", U107)
    assert r["ids"] == [107, 106]
    assert sorted((rid, u) for _, u, rid in instances(s)) == [(106, U107), (107, "role-local-106")]
    assert len({u for _, u, _ in instances(s)}) == 2 and s["role_lv"]["role-local-106"]["lv"] == 30 and s["role_lv"][U107]["lv"] == 3
    assert s["equip_lv"] == {"107": [5, 5], "106": [1, 1]}


def test_return_when_the_basic_form_is_already_owned_makes_a_copy():
    s = setup(roles_owned=[105, 107], role_lv={"role-local-105": {"lv": 9}, U107: {"lv": 20}})
    P.role_return(Design(), s, U107, {})
    assert sorted((rid, u) for _, u, rid in instances(s)) == [(105, "role-local-105"), (105, U107)] and s["role_lv"][U107] == {"lv": 1, "xp": 0}
    assert s["role_lv"]["role-local-105"] == {"lv": 9}


def test_power_and_shop_work_copies_carry_the_keys_the_capacity_and_clean_start_rules_read():
    from server.modules import role_shop
    assert {"role_max_extra", "star_plates", "kizuna"} <= set(N.POWER_KEYS) and {"role_max_extra", "equip_lv", "equip_ovr"} <= set(role_shop.KEYS)
