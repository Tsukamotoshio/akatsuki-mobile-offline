"""觉醒（262 → 518）：规则（services/role_advancing、role_instances.transform）和路由（modules/role）。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_LEVEL, C_ROLE, S_ROLE                              # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import role_advancing as A                    # noqa: E402
from server.services import role_training as T                     # noqa: E402
from server.services.role_data import instances                    # noqa: E402
from server.services.role_instances import transform               # noqa: E402
from server.tests.ship import aboard                               # noqa: E402
from server.tests.test_role_training import Design as Base, Legacy, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
UP, UP_SPECIAL = 9001, 9002
# 104（★2、等级组 1：1 – 4 级）→ 普通觉醒 105（★3、等级组 2：1 – 3 级）→ 究極覺醒 107（★3、等级组 3：30 – 32 级）
TABLES["level"].update({2: {"_lvMin": 1, "_lvMax": 3, "_ivalIdStart": 11}, 3: {"_lvMin": 30, "_lvMax": 32, "_ivalIdStart": 11}})
TABLES["role"].update({r["_id"]: r for r in (
    dict(role(104, 100, craft_group=500), _rarity=2, _next=105, _upgradeRequest=UP, _upgradeBonusChance=100),
    dict(role(105, 100, craft_group=500), _rarity=3, _levelGroup=2, _specialNext=107, _specialUpgradeRequest=UP_SPECIAL,
         _specialUpgradeRoles="86", _specialUpgradeMaterialRank=2, _specialCatalystNum=1, _specialCatalystRank=3),
    dict(role(107, 100, craft_group=500), _rarity=3, _levelGroup=3),
    dict(role(204, 200, training=2, catalyst=1), _rarity=2, _upgradeBonusChance=10),    # 标志 1：不同角色也加成功率
    dict(role(205, 200, training=2), _rarity=2, _upgradeBonusChance=10),
    dict(role(206, 200, training=2), _rarity=3),                                         # 稀有度不对
    dict(role(86, 86), _rarity=3, _specialUpgradeMaterialRank=1),                        # 究極覺醒素材（在 _specialUpgradeRoles 里）
    dict(role(88, 88, consume=0), _rarity=2),                                            # 不能用来觉醒
)})
TABLES["upgrade"] = {UP: {"_chance": 40, "_cost": 7001, "_condition1": 1, "_param1": 4},
                     UP_SPECIAL: {"_chance": 100, "_cost": 7002, "_condition1": 0, "_param1": 0}}
TABLES["cost"] = {7001: {"_currType": [16], "_currAmount": [500], "_itemId": [], "_itemAmount": []},
                  7002: {"_currType": [16], "_currAmount": [900], "_itemId": [], "_itemAmount": []}}
BASE, M1, M2 = "role-local-104", "role-local-204", "role-local-205"
SPECIAL_BASE = "role-local-105"
DUPE = "role-local-104#1"


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


def setup(**extra):
    s = state(roles_owned=[104, 204, 205, 206, 86, 88], role_lv={BASE: {"lv": 4, "xp": 0}}, currencies={"16": [2000, 0]})
    s.update(extra)
    return s


def run(s, target, mats, special=False, roll=1, crafts=None):
    return A.advance(Design(), s, target, mats, special, crafts if crafts is not None else {"500": {"crafts": [101]}},
                     random.Random(1), roll=roll)


def uids(s):
    return [(rid, uid) for _, uid, rid in instances(s)]


def test_success_changes_the_form_keeps_the_uid_and_resets_the_level():
    s = setup(deploy=[104], equip_lv={"104": [3, 5]}, equip_ovr={"105": [0, 9]}, orbments={BASE: {"master_iid": 1}})
    r = run(s, BASE, [M1, M2], roll=50)
    assert r["ok"] and (r["old_id"], r["id"], r["chance"], r["cost"]) == (104, 105, 50, 7001)      # 40 + 204 的 10（205 没有标志 1、不同角色）
    assert (105, BASE) in uids(s) and 104 not in s["roles_owned"] and s["roles_owned"] == [206, 86, 88, 105]
    assert s["role_lv"][BASE] == {"lv": 1, "xp": 0} and s["role_uid_override"] == {"105": BASE} and s["deploy"] == [105]
    assert s["equip_lv"] == {"105": [3, 5]} and s["equip_ovr"]["105"] == [0, 9] and s["orbments"][BASE] == {"master_iid": 1}
    assert s["currencies"]["16"] == [1500, 0] and s["_orbment_dirty"]


def test_failed_roll_still_eats_the_materials_and_the_cost_but_keeps_the_role():
    s = setup()
    r = run(s, BASE, [M1, M2], roll=51)
    assert not r["ok"] and (104, BASE) in uids(s) and s["role_lv"][BASE] == {"lv": 4, "xp": 0}
    assert s["currencies"]["16"] == [1500, 0] and s["roles_owned"] == [104, 206, 86, 88]


def test_same_name_material_makes_it_certain_and_upgrades_a_craft():
    s = setup(role_dupes={"104": [DUPE]}, role_luck={BASE: 5, DUPE: 7})
    r = run(s, BASE, [DUPE, M1], roll=100)
    assert r["ok"] and r["chance"] == 100 and r["crafts"] == [("upgrade", 101, 102)] and s["role_luck"][BASE] == 12
    assert s["craft_swap"] == {"500": {"101": 102}} and "104" not in s["role_dupes"]


def test_special_advance_uses_special_materials_and_goes_to_the_special_next_form():
    s = setup(roles_owned=[105, 86], role_lv={SPECIAL_BASE: {"lv": 3, "xp": 0}})
    r = run(s, SPECIAL_BASE, ["role-local-86"], special=True, roll=100)
    assert r["ok"] and (r["old_id"], r["id"]) == (105, 107) and s["roles_owned"] == [107]
    assert s["role_lv"][SPECIAL_BASE] == {"lv": 30, "xp": 0} and s["currencies"]["16"] == [1100, 0]


def test_validation_failures_change_nothing():
    base = setup(role_dupes={"104": [DUPE]}, role_locked=[M2])
    cases = [("nobody", [M1, M2], False), (BASE, [M1], False), (BASE, [M1, M2, "role-local-206"], False),
             (BASE, [M1, M1], False), (BASE, [BASE, M1], False), (BASE, [M1, M2], False),                 # M2 上锁
             (BASE, [M1, "role-local-206"], False),                                                                   # 稀有度不对
             (BASE, [M1, "role-local-88"], False),                                                                    # 不能觉醒
             (BASE, [M1, "role-local-86"], False),                                                                    # 究極覺醒素材不能当普通素材
             (BASE, [M1, DUPE], True),                                                                                # 特殊觉醒：目标没有下一形态
             (BASE, [M1, DUPE], False, {"airship": aboard(BASE, away=True)}),                                               # 目标遠征
             (BASE, [M1, DUPE], False, {"deploy": [104], "team_sub": [204], "team_sub_uids": [M1]})]                                                   # 素材在编成
    for target, mats, special, *more in cases:
        s = copy.deepcopy({**base, **(more[0] if more else {})})
        before = copy.deepcopy(s)
        with pytest.raises(T.Failed) as info:
            run(s, target, mats, special)
        assert str(info.value)
        assert s == before
    s = setup(role_dupes={"104": [DUPE]}, role_lv={BASE: {"lv": 3, "xp": 0}})                                              # 没满级
    with pytest.raises(T.Failed):
        run(s, BASE, [M1, DUPE])
    s = setup(role_dupes={"104": [DUPE]}, currencies={"16": [499, 0]})                                                      # 钱不够
    with pytest.raises(T.Failed):
        run(s, BASE, [M1, DUPE])
    assert s["currencies"]["16"] == [499, 0] and s["roles_owned"][:2] == [104, 204]
    s = setup(roles_owned=[105, 204, 205, 86], role_lv={SPECIAL_BASE: {"lv": 3, "xp": 0}})
    with pytest.raises(T.Failed):                                                                                          # 特殊觉醒要究極覺醒素材
        run(s, SPECIAL_BASE, [M1], special=True)


def test_special_material_rule_accepts_same_group_with_a_rank_not_above_the_targets():
    TABLES["role"][108] = dict(role(108, 100), _rarity=3, _specialUpgradeMaterialRank=2)
    TABLES["role"][109] = dict(role(109, 100), _rarity=3, _specialUpgradeMaterialRank=3)
    try:
        s = setup(roles_owned=[105, 108, 109], role_lv={SPECIAL_BASE: {"lv": 3, "xp": 0}})
        assert run(s, SPECIAL_BASE, ["role-local-108"], special=True, roll=1)["ok"]                                        # 同组、2 不大于 2
        s = setup(roles_owned=[105, 108, 109], role_lv={SPECIAL_BASE: {"lv": 3, "xp": 0}})
        with pytest.raises(T.Failed):
            run(s, SPECIAL_BASE, ["role-local-109"], special=True)                                                         # 3 比目标的 2 高
    finally:
        del TABLES["role"][108], TABLES["role"][109]


def test_transform_cases():
    # 本体觉醒、旧形态还有複製体：旧形态留下複製体，本体记 role_base_gone
    s = {"roles_owned": [201, 104], "role_dupes": {"104": ["d1"]}}
    transform(s, "role-local-104", 104, 105)
    assert s["roles_owned"] == [201, 104, 105] and s["role_base_gone"] == ["104"] and s["role_uid_override"] == {"105": "role-local-104"}
    assert s["role_dupes"] == {"104": ["d1"]} and uids(s)[1:] == [(104, "d1"), (105, "role-local-104")]
    # 複製体觉醒、新形态已经有了：作为新形态的複製体并进去，uid 不变
    s = {"roles_owned": [104, 105], "role_dupes": {"104": ["d1"]}}
    transform(s, "d1", 104, 105)
    assert s["roles_owned"] == [104, 105] and s["role_dupes"] == {"105": ["d1"]} and s["role_base_gone"] == []
    # 本体已解雇、只剩一只複製体觉醒：旧形态整个消失
    s = {"roles_owned": [104], "role_dupes": {"104": ["d1"]}, "role_base_gone": ["104"]}
    transform(s, "d1", 104, 105)
    assert s["roles_owned"] == [105] and s["role_base_gone"] == [] and s["role_dupes"] == {} and s["role_uid_override"] == {"105": "d1"}
    # 形态不变（再誕生）：什么都不改
    s = {"roles_owned": [104]}
    transform(s, "role-local-104", 104, 104)
    assert s == {"roles_owned": [104]}
    # 觉醒到的形态正好是这个 uid 的默认形态时不留 override
    s = {"roles_owned": [104], "role_uid_override": {"104": "role-local-105"}}
    transform(s, "role-local-105", 104, 105)
    assert s["role_uid_override"] == {}
    # 名单按位置和 uid 名单对应：只换这只站的那一格；两只同角色都在编成里时不能被一起改、也不能被去重
    s = {"roles_owned": [104, 105], "deploy": [104, 105], "deploy_uids": ["role-local-104", "role-local-105"], "team_sub": [104],
         "team_sub_uids": ["role-local-104"]}
    transform(s, "role-local-104", 104, 105)
    assert s["deploy"] == [105, 105] and s["team_sub"] == [105]
    s = {"roles_owned": [104], "role_dupes": {"104": ["d1"]}, "deploy": [104, 104], "deploy_uids": ["role-local-104", "d1"]}
    transform(s, "d1", 104, 105)                                                     # 複製体觉醒：它那一格换，本体那一格不动
    assert s["deploy"] == [104, 105] and s["deploy_uids"] == ["role-local-104", "d1"]
    s = {"roles_owned": [104], "role_dupes": {"104": ["d1"]}, "role_base_gone": ["104"], "deploy": [104], "deploy_uids": ["d1"]}
    transform(s, "d1", 104, 105)                                                     # 旧形态最后一只走了：名单里不留旧 id
    assert s["deploy"] == [105]
    s = {"roles_owned": [104], "deploy": [104, 7]}                                    # 老存档没有 uid 名单：按角色 id 换
    transform(s, "role-local-104", 104, 105)
    assert s["deploy"] == [105, 7]
    for who, after in (("d1", [105, 302]), ("role-local-104", [104, 302])):          # 剧情加入的 302 没有 uid，站着的是複製体
        s = {"roles_owned": [104, 302], "role_dupes": {"104": ["d1"]}, "deploy": [104, 302], "deploy_uids": ["d1"]}
        transform(s, who, 104, 105)
        assert s["deploy"] == after


def test_a_new_104_after_the_old_one_awakened_does_not_touch_the_awakened_role():
    from server.services.role_instances import grant
    s = setup(orbments={BASE: {"master_iid": 1}}, equip_items={BASE: {"1": {"iid": 5}}}, role_dupe_serial=3)
    assert run(s, BASE, [M1, M2], roll=1)["ok"]
    assert grant(s, 104) == "new"                                                     # 又抽到 104：默认 uid 已经是觉醒后的 105 在用
    mine = {rid: uid for rid, uid in uids(s)}
    assert mine[105] == BASE and mine[104] == "role-local-104#4"
    assert s["role_lv"][BASE] == {"lv": 1, "xp": 0} and s["orbments"][BASE] == {"master_iid": 1} and BASE in s["equip_items"]
    assert len({uid for _, uid in uids(s)}) == len(uids(s))                           # uid 不重复
    d = {"roles_owned": [105], "role_dupes": {"105": ["role-local-104"]}, "role_lv": {"role-local-104": {"lv": 9}}}
    assert grant(d, 104) == "new" and d["role_lv"]["role-local-104"] == {"lv": 9}      # 觉醒进来的複製体也一样


def call(session, legacy, texts, flags=(0, 1)):
    router = Router()
    N.register(router)
    ctx = Ctx(None, session, design=Design(), legacy=legacy.providers(), events=legacy.counted)
    return router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[N.ADVANCE], list(flags)], strs=[list(texts)]))


def test_route_success_replies_then_resyncs_roles_and_levels():
    legacy, session = Legacy(), setup(role_dupes={"104": [DUPE]})
    out = call(session, legacy, [BASE + "," + DUPE + "," + M1], (0, 1))                 # 同名素材：成功率 100，必成功
    order = cmds(out)
    assert order.index((C_ROLE, 518)) < order.index((C_ROLE, 513)) < order.index((C_LEVEL, 512))
    assert out[order.index((C_ROLE, 518))].u32[1] == (1,) and legacy.counted[0]["awaken"] == 1
    sync = [r.strs[0][0] for r in out if r.index == C_ROLE and r.u32[0][0] == 513][1:]       # 第一条是片数
    roles = json.loads("".join(sync))["roles_data"]
    assert roles["105"]["uid"] == BASE and roles["105"]["level"] == 1 and "104" not in roles and "204" not in roles
    assert session["currencies"]["16"] == [1500, 0] and session["roles_owned"].count(105) == 1


def test_route_failure_replies_zero_and_keeps_the_session():
    session = setup(role_locked=[M2])
    before = copy.deepcopy(session)
    out = call(session, Legacy(), [BASE + "," + M1 + "," + M2])
    assert cmds(out) == [(C_ROLE, 518)] and out[0].u32[1] == (0,) and session == before


def test_route_special_flag_is_the_second_number_zero():
    legacy, session = Legacy(), setup(roles_owned=[105, 86], role_lv={SPECIAL_BASE: {"lv": 3, "xp": 0}})
    out = call(session, legacy, [SPECIAL_BASE + ",role-local-86"], (0, 0))
    assert out[cmds(out).index((C_ROLE, 518))].u32[1] == (1,) and session["roles_owned"] == [107]


def test_a_duplicate_holding_a_team_slot_cannot_be_a_material():
    s = setup(role_dupes={"104": [DUPE]}, deploy=[104], deploy_uids=[DUPE])
    with pytest.raises(T.Failed, match="编成"):
        run(s, BASE, [M1, DUPE])


def test_failed_roll_through_the_route_still_resyncs_and_reports_zero(monkeypatch):
    legacy, session = Legacy(), setup()
    monkeypatch.setattr(A._random, "randint", lambda a, b: 100)                       # 成功率 50：必失败
    out = call(session, legacy, [BASE + "," + M1 + "," + M2], (0, 1))
    order = cmds(out)
    assert out[order.index((C_ROLE, 518))].u32[1] == (0,)
    assert (C_ROLE, 513) in order and (C_LEVEL, 512) in order and legacy.counted == [{"awaken_fail": 1}]
    assert session["currencies"]["16"] == [1500, 0] and session["roles_owned"] == [104, 206, 86, 88]     # 素材没了、角色还是原样


def test_missing_flags_are_refused_not_guessed():
    session = setup()
    before = copy.deepcopy(session)
    router = Router()
    N.register(router)
    ctx = Ctx(None, session, design=Design(), legacy=Legacy().providers())
    out = router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[N.ADVANCE], [1]], strs=[[BASE + "," + M1 + "," + M2]]))
    assert cmds(out) == [(C_ROLE, 518)] and out[0].u32[1] == (0,) and session == before


def test_an_error_after_validation_is_not_committed():
    legacy = Legacy()
    session = setup(role_dupes={"104": [DUPE]})
    before = copy.deepcopy(session)
    original = A.Crafts.train
    A.Crafts.train = lambda *a, **k: 1 / 0                                            # 校验之后才出错
    try:
        out = call(session, legacy, [BASE + "," + DUPE + "," + M1], (0, 1))
    finally:
        A.Crafts.train = original
    assert cmds(out) == [(C_ROLE, 518)] and out[0].u32[1] == (0,) and session == before and legacy.counted == []
