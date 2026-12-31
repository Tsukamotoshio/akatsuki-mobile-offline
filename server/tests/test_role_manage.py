"""解雇、扩充角色栏、换装、图鉴（services/role_manage 和 modules/role 的路由）。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_LEVEL, C_ROLE, S_ROLE      # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import role_manage as M                       # noqa: E402
from server.services import role_training as T                     # noqa: E402
from server.services.role_data import instances                    # noqa: E402
from server.tests.ship import aboard                               # noqa: E402
from server.tests.test_role_training import Design as Base, TABLES as BASE_TABLES, SWORD, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
# 角色组 300 的两套衣装：★2 普通 301 / 制服 302（装扮 9001 / 9002，同档位 7），觉醒后的 ★3 普通 311 / 制服 312（档位 8）
TABLES["role"].update({r["_id"]: r for r in (
    dict(role(301, 300), _rarity=2, _avatarId=9001, _avatarSwitchGroup=7),
    dict(role(302, 300), _rarity=2, _avatarId=9002, _avatarSwitchGroup=7),
    dict(role(311, 300), _rarity=3, _avatarId=9001, _avatarSwitchGroup=8),
    dict(role(312, 300), _rarity=3, _avatarId=9002, _avatarSwitchGroup=8),
    dict(role(201, 201), _disband=1000), dict(role(401, 401), _disband=300), dict(role(402, 402), _disband=300),
    dict(role(403, 403, consume=0)),
    dict(role(500, 500), _faction=1),                                               # 敌方阵营不进图鉴
)})
TABLES["role"][401]["_disband"] = 300
BASE, U401, U402 = "role-local-104", "role-local-401", "role-local-402"


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


def setup(**extra):
    s = state(roles_owned=[201, 401, 402, 403, 104], currencies={"1": [200, 0], "16": [0, 0]})
    s.update(extra)
    return s


def disband(s, uids, limit=50):
    return M.disband(Design(), s, uids, limit)


def test_disband_refunds_mira_and_returns_the_gear():
    s = setup(equip_items={U401: {"1": {"iid": SWORD, "slot": 7, "attr": {}}}})
    r = disband(s, [U401, U402])
    assert (r["count"], r["mira"]) == (2, 600) and s["currencies"]["16"] == [600, 0] and s["roles_owned"] == [201, 403, 104]
    assert U401 not in s["equip_items"] and any(rec["slot"] != 7 for rec in s["items"].values())


def test_disband_refusals_change_nothing():
    base = setup(role_locked=[U402], role_dupes={"201": ["role-local-201#9"]}, deploy=[201], deploy_uids=["role-local-201#9"])
    cases = [([], {}), (["nobody"], {}), ([U401, U401], {}), ([U402], {}), (["role-local-403"], {}),            # 上锁、不能解雇
             (["role-local-201#9"], {}), ([U401], {"deploy": [401], "deploy_uids": [U401]}),                    # 占着编成位、在编成里
             ([U401], {"airship": aboard(U401)}), ([U401, "role-local-403"], {})]
    for uids, more in cases:
        s = copy.deepcopy({**base, **more})
        before = copy.deepcopy(s)
        with pytest.raises(T.Failed):
            disband(s, uids)
        assert s == before
    s = setup()
    with pytest.raises(T.Failed):
        disband(s, ["role-local-201"])                                               # 固定角色的最后一只
    s = setup(role_dupes={"201": ["role-local-201#9"]})
    assert disband(s, ["role-local-201#9"])["count"] == 1                            # 还剩别的实例就行
    with pytest.raises(T.Failed):
        disband(setup(), [U401, U402], limit=1)                                      # 超过一次的个数


def call(session, cmd, ints=(), texts=()):
    router = Router()
    N.register(router)
    ctx = Ctx(None, session, design=Design())
    return router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[cmd], list(ints)], strs=[list(texts)]))


def test_disband_route_syncs_before_replying_and_failure_replies_zeros():
    session = setup()
    out = call(session, N.DISBAND, texts=[U401 + "," + U402])
    order = cmds(out)
    assert order.index((C_ROLE, 513)) < order.index((C_LEVEL, 512)) < order.index((C_ROLE, 521))
    assert out[order.index((C_ROLE, 521))].u32[1] == (2, 600) and 401 not in session["roles_owned"]
    assert call(session, N.ALL_DISBAND, texts=["role-local-403"])[0].u32[1] == (0, 0)
    before = copy.deepcopy(session)
    out = call(session, N.DISBAND, texts=["nobody"])
    assert cmds(out) == [(C_ROLE, 521)] and out[0].u32[1] == (0, 0) and session == before


def test_all_disband_has_no_count_limit():
    uids = ["role-local-%d#%d" % (401, i) for i in range(1, 61)]
    s = setup(role_dupes={"401": list(uids)})
    assert disband(s, uids, limit=None)["count"] == 60
    with pytest.raises(T.Failed):
        disband(setup(role_dupes={"401": list(uids)}), uids, limit=50)


def test_expand_charges_bc_and_stops_at_the_cap():
    s = setup()
    r = M.expand(s)
    assert s["role_max_extra"] == 5 and s["currencies"]["1"] == [130, 0] and r["capacity"] == 55
    s["currencies"]["1"] = [140, 0]
    assert M.expand(s, 2)["capacity"] == 65 and s["currencies"]["1"] == [0, 0] and s["role_max_extra"] == 15
    poor = setup(currencies={"1": [69, 0]})
    with pytest.raises(T.Failed):
        M.expand(poor)
    assert poor["currencies"]["1"] == [69, 0] and "role_max_extra" not in poor
    full = setup(role_max_extra=950)
    with pytest.raises(T.Failed):
        M.expand(full)


def test_expand_route_replies_the_new_max_number_or_the_old_one():
    session = setup()
    out = call(session, N.EXPAND, [1])
    assert cmds(out)[-1] == (C_ROLE, 520) and out[-1].u32[1] == (-750 + 5,) and session["role_max_extra"] == 5
    assert any(r.index == C_CURRENCY for r in out)
    session["currencies"]["1"] = [0, 0]
    before = copy.deepcopy(session)
    out = call(session, N.EXPAND, [1])
    assert cmds(out) == [(C_ROLE, 520)] and out[0].u32[1] == (-750 + 5,) and session == before


def test_avatar_lookup_follows_group_and_switch_group_and_ignores_enemy_rows():
    d = Design()
    assert M.avatar_target(d, 301, 9002) == 302 and M.avatar_target(d, 311, 9002) == 312 and M.avatar_target(d, 301, 9001) == 301
    assert M.avatar_target(d, 301, 7777) == 0 and M.avatar_target(d, 104, 9001) == 0


def test_change_avatar_keeps_the_uid_level_and_gear():
    s = setup(roles_owned=[301], avatar_unlock=[9002], role_lv={"role-local-301": {"lv": 3, "xp": 20}}, deploy=[301],
              deploy_uids=["role-local-301"], orbments={"role-local-301": {"master_iid": 1}}, equip_lv={"301": [2, 3]})
    r = M.change_avatar(Design(), s, "role-local-301", 9002)
    assert (r["old_id"], r["id"]) == (301, 302) and s["roles_owned"] == [302] and s["role_uid_override"] == {"302": "role-local-301"}
    assert s["role_lv"]["role-local-301"] == {"lv": 3, "xp": 20} and s["deploy"] == [302] and s["orbments"]["role-local-301"] == {"master_iid": 1}
    assert s["equip_lv"] == {"302": [2, 3]} and s["avatar_unlock"] == [9002, 9001]
    back = M.change_avatar(Design(), s, "role-local-301", 9001)                                              # 换回去
    assert back["id"] == 301 and s["roles_owned"] == [301] and s["role_uid_override"] == {}


def test_a_recorded_role_changes_only_into_what_it_unlocked():
    uid = "role-local-301"
    s = setup(roles_owned=[301, 302], role_avatars={uid: {}})
    with pytest.raises(M.Failed):
        M.change_avatar(Design(), s, uid, 9002)                                                              # 拥有 302 不等于这一只解锁了
    s = setup(roles_owned=[301], role_avatars={uid: {"9002": 3}})
    M.change_avatar(Design(), s, uid, 9002)
    assert s["role_avatars"][uid] == {"9002": 3, "9001": 0} and M.change_avatar(Design(), s, uid, 9001)["id"] == 301      # 换得回去


def test_change_avatar_refusals_change_nothing():
    base = setup(roles_owned=[301, 104])
    for uid, avatar in [("nobody", 9002), ("role-local-301", 9002), ("role-local-301", 9001), ("role-local-104", 9001), ("role-local-301", 5)]:
        s = copy.deepcopy(base)
        with pytest.raises(T.Failed):
            M.change_avatar(Design(), s, uid, avatar)
        assert s == base                                                              # 没拿到装扮 9002、已经是 9001、没有这个装扮


def test_avatar_route_syncs_then_replies_with_the_uid_and_failure_still_replies():
    session = setup(roles_owned=[301], avatar_unlock=[9002])
    out = call(session, N.AVATAR, [9002], ["role-local-301"])
    order = cmds(out)
    assert order.index((C_ROLE, 513)) < order.index((C_LEVEL, 512)) < order.index((C_ROLE, 528)) and out[order.index((C_ROLE, 528))].strs == (("role-local-301",),)
    assert out[order.index((C_ROLE, 528))].u32 == ((528,), ()) and session["roles_owned"] == [302]
    before = copy.deepcopy(session)
    out = call(session, N.AVATAR, [1], ["role-local-301"])
    assert cmds(out) == [(C_ROLE, 528)] and session == before


def test_records_lists_the_role_groups_ever_owned():
    session = setup(roles_owned=[301, 500], role_book=[999, 201])
    out = call(session, N.RECORDS)
    assert cmds(out) == [(C_ROLE, 529)] and json.loads(out[0].strs[0][0]) == [201, 300, 999] and session["role_book"] == [201, 300, 999]


def test_protected_role_stays_protected_after_an_avatar_change_or_awakening():
    TABLES["role"][1001] = dict(role(1001, 201), _avatarId=9100, _avatarSwitchGroup=3)        # 201 组换装后的形态（id 变了、组不变）
    try:
        s = setup(roles_owned=[1001, 401])
        s["role_uid_override"] = {"1001": "role-local-201"}
        with pytest.raises(T.Failed, match="固定角色"):
            disband(s, ["role-local-201"])
        s["role_dupes"] = {"1001": ["role-local-1001#1"]}
        assert disband(s, ["role-local-201"])["count"] == 1                                   # 同组还有别的实例就行
        with pytest.raises(T.Failed, match="固定角色"):
            disband(setup(roles_owned=[1001], role_uid_override={"1001": "role-local-201"}, role_dupes={"1001": ["d"]}),
                    ["role-local-201", "d"])                                                  # 一次全解雇也不行
    finally:
        del TABLES["role"][1001]


def test_role_book_remembers_groups_before_the_role_leaves():
    s = setup()
    disband(s, [U401, U402])
    assert M.book(Design(), s) == [100, 201, 401, 402, 403]                               # 401、402 已经不在了，但组记下来了


def test_change_avatar_clamps_the_level_to_the_new_level_group():
    TABLES["level"][9] = {"_lvMin": 1, "_lvMax": 2, "_ivalIdStart": 11}
    TABLES["role"][302]["_levelGroup"] = 9
    try:
        s = setup(roles_owned=[301], avatar_unlock=[9002], role_lv={"role-local-301": {"lv": 4, "xp": 7}})
        M.change_avatar(Design(), s, "role-local-301", 9002)
        assert s["role_lv"]["role-local-301"] == {"lv": 2, "xp": 7}
    finally:
        del TABLES["level"][9]
        TABLES["role"][302]["_levelGroup"] = 1


def test_expand_cap_edges():
    s = setup(role_max_extra=945, currencies={"1": [500, 0]})
    assert M.expand(s)["capacity"] == 1000
    with pytest.raises(T.Failed):
        M.expand(s)
    s = setup(role_max_extra=945, currencies={"1": [500, 0]})
    with pytest.raises(T.Failed):
        M.expand(s, 2)
    assert s["role_max_extra"] == 945 and s["currencies"]["1"] == [500, 0]
