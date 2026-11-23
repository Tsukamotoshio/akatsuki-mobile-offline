"""角色商店（指名召集）：兑换和有效 id。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_GENERAL, C_ROLE, C_ROLE_SHOP, S_ROLE_SHOP  # noqa: E402
from server.modules import role as R                               # noqa: E402
from server.modules import role_shop as N                          # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services.role_data import instances                    # noqa: E402
from server.services.role_training import Failed                   # noqa: E402
from server.tests.test_role_training import Design as Base, Legacy, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
SOUL, COMMON, PRO = 1110, 1000, 999
TABLES["role"].update({r["_id"]: r for r in (role(61, 61), role(66, 66))})
TABLES["role_shop"] = {113: {"_id": 113, "_roleID": 61, "_itemID": SOUL, "_itemCount": 20, "CondQuestID": 0, "_notify": 4},
                       118: {"_id": 118, "_roleID": 66, "_itemID": 1115, "_itemCount": 60, "CondQuestID": 0, "_notify": 0}}
TABLES["system_define"] = {15: {"_defineInt": PRO}, 16: {"_defineInt": COMMON}}
for iid in (SOUL, COMMON, PRO, 1115):
    TABLES["item"][iid] = {"_class": 9, "_setting": 14, "_storage_stack": 9999}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


def setup(**extra):
    items = {str(SOUL): {"a": 30, "slot": 1, "bp": 9}, str(COMMON): {"a": 100, "slot": 2, "bp": 9}, "1115": {"a": 59, "slot": 3, "bp": 9}}
    s = state(roles_owned=[201], items=items, item_slot_next=4)
    s.update(extra)
    return s


def count(s, iid):
    return sum(r["a"] for k, r in s["items"].items() if int(k.split("@")[0]) == iid)


def test_exchange_pays_with_the_role_coupons_first_then_the_common_coupon():
    s = setup()
    r = N.exchange(Design(), s, 61, 2)                                     # 要 40：专属 30 + 券 10
    assert (count(s, SOUL), count(s, COMMON), r["got_new"], r["used"]) == (0, 90, True, {SOUL: 30, COMMON: 10})
    assert [(rid, u) for _, u, rid in instances(s)] == [(201, "role-local-201"), (61, "role-local-61"), (61, "role-local-61#1")]


def test_exchange_for_an_owned_role_makes_copies_and_rows_without_a_coupon_flag_cannot_use_the_common_coupon():
    s = setup(roles_owned=[201, 61])
    N.exchange(Design(), s, 61, 1)
    assert [rid for _, _, rid in instances(s)] == [201, 61, 61]
    with pytest.raises(Failed):
        N.exchange(Design(), s, 66, 1)                                     # 66 的券是 59 < 60，行上没有通用券标志
    assert count(s, 1115) == 59


def test_exchange_refusals_change_nothing():
    base = setup(roles_owned=list(range(1, 50)) + [201], currencies={})
    for role_id, times in [(999, 1), (61, 0), (61, 2), (61, 5)]:
        s = copy.deepcopy(base)
        with pytest.raises(Failed):
            N.exchange(Design(), s, role_id, times)
        assert s == base


def call(session, cmd, ints=()):
    router = Router()
    N.register(router)
    legacy = Legacy().providers()
    legacy.update(roles_teams=lambda saved: R.load_teams(saved, R.EMPTY_TEAM, R.DEFAULT_DEPLOY),
                  roles_sync=lambda teams: R.sync_messages(Design(), session, legacy, teams)[1], role_named=lambda *a: None, roles_got=lambda rids: None)
    ctx = Ctx(None, session, design=Design(), legacy=legacy)
    return router.dispatch(ctx, Rpc.make(S_ROLE_SHOP, u32=[[cmd], list(ints)]))


def test_route_replies_after_syncing_and_failures_reply_65535_and_the_full_roster_message():
    session = setup()
    out = call(session, N.EXCHANGE, [61, 0, 1])
    order = cmds(out)
    assert order.index((C_ROLE, 513)) < order.index((C_ROLE_SHOP, 528)) and out[order.index((C_ROLE_SHOP, 528))].u32[1] == (61,)
    assert (C_BACKPACK, 145) in order and 61 in session["roles_owned"]
    before = copy.deepcopy(session)
    assert call(session, N.EXCHANGE, [999, 0, 1])[0].u32 == ((65535,), (1,)) and session == before
    full = setup(roles_owned=list(range(1, 51)))
    out = call(full, N.EXCHANGE, [61, 0, 1])
    assert cmds(out) == [(C_GENERAL, 530), (C_ROLE_SHOP, 65535)]


def test_valid_ids_lists_every_row():
    out = call(setup(), N.VALID_IDS)
    assert cmds(out) == [(C_ROLE_SHOP, 529)] and json.loads(out[0].strs[0][0]) == {"ids": [113, 118]}      # 客户端要 {"ids": […]}，裸数组解析失败
