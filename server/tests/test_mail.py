"""邮件（services/mail 和 modules/mail）：列表、领取（背包 / 角色栏放不下不领）、全部领取、删除。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_MAIL, C_ROLE, S_MAIL  # noqa: E402
from server.modules import mail as N                               # noqa: E402
from server.modules import role as R                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import mail as M                              # noqa: E402
from server.services.rewards import Rewards                        # noqa: E402
from server.tests.test_role_training import Design as Base, Legacy, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
POTION, SEPITH = 700, 701
TABLES["item"].update({POTION: {"_class": 2, "_setting": 14, "_storage_stack": 99}, SEPITH: {"_class": 3, "_setting": 14, "_storage_stack": 999}})
TABLES["role"][66] = role(66, 66)
TABLES["giftbox"] = {301: {"_typeData": [1, 2], "_pidData": [16, POTION], "_amountData": [100, 2], "_id": 301}}
TABLES["itemdrop"] = {}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


def mail(uid, **kw):
    return {"uid": uid, "format": 1, "read": False, "ts": 5, "subject": "s", "sender": "x", "content": "c", **kw}


def setup(*mails, **extra):
    s = state(roles_owned=[201], mails=list(mails), items={}, item_slot_next=1, currencies={"16": [0, 0]})
    s.update(extra)
    return s


R_ = Rewards(TABLES["giftbox"], TABLES["itemdrop"])


def test_list_item_has_the_client_fields_and_unread_counts_unread_only():
    m = mail("a", items={POTION: 3}, currencies={1: 5}, role={66: 1}, giftbox=301)
    item = M.list_item(m)
    assert item["2"] == "a" and item["3"] is False and item["4"] == ["c"] and json.loads(item["6"])["7"] == 301
    assert json.loads(json.loads(item["6"])["9"]) == {str(POTION): 3}
    assert M.unread(setup(m, mail("b", read=True))) == 1


def test_receive_pays_items_currency_giftbox_and_roles_and_marks_it_read():
    s = setup(mail("a", items={POTION: 3}, currencies={16: 50}, giftbox=301, role={66: 2}))
    r = M.receive(Design(), s, "a", R_)
    assert s["mails"][0]["read"] and s["currencies"]["16"] == [150, 0]                         # 50 + 礼盒 100
    assert sum(rec["a"] for rec in s["items"].values()) == 5 and r["roles"] == [66]
    assert [rid for rid in s["roles_owned"]] == [201, 66] and s["role_dupes"] == {"66": ["role-local-66#1"]}


def test_receive_refuses_when_the_roster_or_the_bag_is_full_and_changes_nothing():
    s = setup(mail("a", role={66: 2}), roles_owned=list(range(1, 50)) + [201])
    base = copy.deepcopy(s)
    with pytest.raises(M.Refused) as e:
        M.receive(Design(), s, "a", R_)
    assert e.value.errno == M.ROLE_FULL and s == base
    s = setup(mail("b", items={POTION: 1}), items={str(i): {"a": 1, "slot": i, "bp": 3} for i in range(1, 151)}, item_slot_next=151)
    base = copy.deepcopy(s)
    with pytest.raises(M.Refused) as e:
        M.receive(Design(), s, "b", R_)
    assert e.value.errno == M.BACKPACK_FULL and s == base                                    # 倉庫 150 格已满（假表里这个物品进倉庫页签）


def test_receive_is_idempotent_and_unknown_or_invite_mails_are_refused():
    s = setup(mail("a", currencies={16: 50}), mail("inv", format=31, currencies={16: 9}))
    M.receive(Design(), s, "a", R_)
    for uid, errno in (("a", M.SUCCESS), ("nope", M.DOESNT_EXIST), ("inv", M.SUCCESS)):
        with pytest.raises(M.Refused) as e:
            M.receive(Design(), s, uid, R_)
        assert e.value.errno == errno
    assert s["currencies"]["16"] == [50, 0] and not s["mails"][1]["read"]


def test_receive_all_skips_invites_and_mails_that_do_not_fit():
    s = setup(mail("a", currencies={16: 10}), mail("inv", format=31, currencies={16: 99}), mail("big", role={66: 60}), mail("b", currencies={16: 5}))
    errno, uids, total = M.receive_all(Design(), s, R_)
    assert (errno, uids) == (M.ROLE_FULL, ["a", "b"]) and s["currencies"]["16"] == [15, 0] and [m["read"] for m in s["mails"]] == [True, False, False, True]


def call(session, cmd, texts=(), legacy=None):
    router = Router()
    N.register(router)
    providers = (legacy or Legacy()).providers()
    providers.update(roles_teams=lambda saved: R.load_teams(saved, R.EMPTY_TEAM, R.DEFAULT_DEPLOY),
                     roles_sync=lambda teams: R.sync_messages(Design(), session, providers, teams)[1], roles_got=lambda rids: None)
    ctx = Ctx(None, session, design=Design(), legacy=providers)
    return router.dispatch(ctx, Rpc.make(S_MAIL, u32=[[cmd], []], u64=[[77]], strs=[list(texts)]))


def test_routes_echo_the_request_id_and_reply_in_the_client_shapes():
    s = setup(mail("a", currencies={16: 50}, role={66: 1}), mail("b"))
    out = call(s, N.UNREAD)
    assert out[0].u32 == ((4,), (0, 2)) and out[0].u64 == ((77,),)
    out = call(s, N.LIST)
    assert out[0].u32 == ((2,), (0, 1)) and [m["2"] for m in json.loads(out[0].strs[0][0])] == ["a", "b"]
    out = call(s, N.RECEIVE, ["a"])
    order = cmds(out)
    assert order.index((C_ROLE, 513)) < order.index((C_MAIL, 6)) and (C_CURRENCY, 513) in order and out[order.index((C_MAIL, 6))].u32[1] == (0,)
    assert 66 in s["roles_owned"] and s["currencies"]["16"] == [50, 0]
    out = call(s, N.RECEIVE_ALL)
    assert out[-1].u32 == ((8,), (0,)) and json.loads(out[-1].strs[0][0]) == ["b"]
    out = call(s, N.DELETE, ["a"])
    assert out[0].u32 == ((10,), (0,)) and [m["uid"] for m in s["mails"]] == ["b"]
    s["mails"].append(mail("c"))
    out = call(s, N.DELETE_ALL)                                                           # 只删已读的：b 已经领过，c 没读
    assert out[0].u32 == ((12,), (0,)) and json.loads(out[0].strs[0][0]) == ["b"] and [m["uid"] for m in s["mails"]] == ["c"]


def test_a_full_roster_replies_with_the_error_and_keeps_the_mail():
    s = setup(mail("a", role={66: 1}), roles_owned=list(range(1, 51)))
    out = call(s, N.RECEIVE, ["a"])
    assert cmds(out) == [(C_MAIL, 6)] and out[0].u32[1] == (22,) and not s["mails"][0]["read"]
    assert call(s, N.RECEIVE, ["zzz"])[0].u32[1] == (19,) and C_BACKPACK
