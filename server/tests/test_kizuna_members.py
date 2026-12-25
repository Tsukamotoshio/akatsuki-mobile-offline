"""羁绊成员（268 → 524）：存档、校验、RoleData 字段、清理。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_ROLE, S_ROLE                              # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import kizuna as K                            # noqa: E402
from server.services import role_training as T                     # noqa: E402
from server.services.role_data import RoleData                     # noqa: E402
from server.services.role_instances import consume                 # noqa: E402
from server.tests.ship import aboard                               # noqa: E402
from server.tests.test_role_training import Design as Base, Legacy, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
for rid, group, rarity in ((501, 5, 5), (601, 6, 4), (602, 6, 4), (701, 7, 4), (801, 8, 4)):
    TABLES["role"][rid] = dict(role(rid, group), _rarity=rarity, _nonRegular=False)
TABLES["role"][801]["_nonRegular"] = True
TABLES["kizuna_unlock"] = {1: {"_roleRarity": 5, "_unlockCount": 2}, 2: {"_roleRarity": 4, "_unlockCount": 1}}
ATTRS = {"hp": 1000, "str": 100, "ats": 100, "def": 100, "adf": 100, "spd": 20}                 # (4000 + 1000 + 1000 + 500 + 500) × 20 // 200 = 700


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


U = {rid: "role-local-%d" % rid for rid in (501, 601, 602, 701, 801)}


def setup(**extra):
    s = state(roles_owned=[501, 601, 602, 701, 801])
    s.update(extra)
    return s


def put(s, owner, members, **kw):
    return K.set_members(Design(), s, U[owner], [U[m] for m in members], kw.get("attrs", lambda uid, rid: ATTRS))


def test_set_members_stores_scores_and_groups_and_replaces_the_old_ones():
    s = setup()
    r = put(s, 501, [601, 701])
    assert r["scores"] == [700, 700] and r["groups"] == [6, 7] and r["old"] == []
    assert s["kizuna"] == {U[501]: {"members": [U[601], U[701]], "scores": [700, 700]}}
    assert json.loads(K.modify_json(r)) == {"role_uid": U[501], "old_members": [], "new_members": [U[601], U[701]],
                                           "score_list": [700, 700], "group_id_list": [6, 7]}
    assert put(s, 501, [701])["old"] == [U[601], U[701]] and s["kizuna"][U[501]]["members"] == [U[701]]
    put(s, 501, [])
    assert "kizuna" in s and s["kizuna"] == {}


def test_set_members_refusals_change_nothing():
    base = setup(deploy=[602], deploy_uids=[U[602]], kizuna={U[701]: {"members": [U[601]], "scores": [1]}})
    cases = [(501, [601, 601]), (501, [501]), (501, ["x"]), (501, [602]), (501, [701]), (501, [801]), (801, [601]),
             (601, [602, 501])]                                                    # 在编成里、自己带着成员、非常规、同角色组 / 超过位数
    for owner, members in cases:
        s = copy.deepcopy(base)
        with pytest.raises(T.Failed):
            K.set_members(Design(), s, U.get(owner, owner), [U.get(m, m) for m in members], lambda uid, rid: ATTRS)
        assert s == base
    with pytest.raises(T.Failed):
        put(copy.deepcopy(base), 501, [701], attrs=lambda uid, rid: None)


def test_role_data_carries_the_kizuna_fields_and_removing_a_role_clears_the_links():
    s = setup()
    put(s, 501, [601])
    data = RoleData(Design()).payload(s)
    assert data["501"]["kizuna_members"] == [U[601]] and data["501"]["kizuna_members_score"] == [700] and data["501"]["kizuna_members_group_id"] == [6]
    assert data["601"]["kizuna_assist"] == U[501] and "kizuna_members" not in data["601"] and "kizuna_assist" not in data["701"]
    assert K.blocked(s, U[501]) and K.blocked(s, U[601]) and not K.blocked(s, U[701])
    consume(s, 601, U[601])
    assert s["kizuna"] == {}


def test_blocked_roles_cannot_be_training_materials():
    s = setup()
    put(s, 501, [601])
    with pytest.raises(T.Failed, match="羁绊"):
        T.train(Design(), s, U[701], [U[601]], {}, __import__("random"))


def call(session, texts, cmd=N.MODIFY_KIZUNA):
    router = Router()
    N.register(router)
    legacy = Legacy().providers()
    legacy["member_attrs"] = lambda uid, rid: ATTRS
    ctx = Ctx(None, session, design=Design(), legacy=legacy)
    return router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[cmd], []], strs=[list(texts)]))


def test_route_replies_one_with_the_json_and_zero_on_failure():
    session = setup()
    out = call(session, [U[501] + "," + U[601]])
    assert cmds(out) == [(C_ROLE, 524)] and out[0].u32[1] == (1,) and json.loads(out[0].strs[0][0])["score_list"] == [700]
    assert session["kizuna"][U[501]]["members"] == [U[601]]
    before = copy.deepcopy(session)
    out = call(session, [U[701] + "," + U[601]])                                      # 601 已经挂在 501 身上
    assert out[0].u32[1] == (0,) and session == before
    assert call(session, [U[501]], N.RELATION)[0].u32 == ((523,), (0,))
