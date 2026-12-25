"""鉴定：一叠每个各抽一次；解析不了、角色栏不够的保留不扣；再点一次什么也没有。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import S_BACKPACK                                  # noqa: E402
from server.modules import equipment as N                          # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402


class Design:
    def table(self, name):
        return {
            "item": {700: {"_class": 8, "_param1": 50, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     701: {"_class": 8, "_param1": 99, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     702: {"_class": 8, "_param1": 51, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     703: {"_class": 8, "_param1": 52, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     800: {"_class": 3, "_setting": 17, "_storage_stack": 999}},
            "item_setting": {17: {"_backpack_group": 1}, 22: {"_backpack_group": 4}},
            "giftbox": {},
            "role": {9998: {"_id": 9998}},
            "itemdrop": {50: {"_type": [2], "_item": [800], "_amount": [2]},
                         51: {"_type": [3], "_item": [9999], "_amount": [1]},
                         52: {"_type": [3], "_item": [9998], "_amount": [1]}},
        }.get(name, {})

    def row(self, name, i):
        return self.table(name).get(i)


@pytest.fixture
def identify(monkeypatch):
    """鉴定一次：(结算画面的内容, 发的消息)。"""
    monkeypatch.setattr(N.gifts, "push_roles", lambda ctx: None)
    router = Router()
    N.register(router)

    def identify(s):
        out = router.dispatch(Ctx(None, s, design=Design()), Rpc.make(S_BACKPACK, u32=[[27], []], u64=[[7]], strs=[[]]))
        assert out[-1].u32 == ((28,), (0, 0)) and out[-1].u64 == ((7,),)
        return json.loads(out[-1].strs[0][0])["identify"], out
    return identify


def pile(slot, n=1):
    return {"a": n, "slot": slot, "bp": 6}


def test_each_one_of_a_pile_is_identified_and_the_unknown_stay(identify):
    s = {"items": {"700": pile(1, 3), "701": pile(2), "702": pile(3), "800": {"a": 1, "slot": 4, "bp": N.B.STORAGE_MAT}}, "item_slot_next": 10}
    shown, out = identify(s)
    assert shown == {"item": {"800": 6}, "currency": {}, "role": {}} and len(out) == 3
    assert set(s["items"]) == {"701", "702", "800"} and s["items"]["800"]["a"] == 7      # 池不存在的、出表里没有的角色的都留着
    assert identify(s)[0] == {"item": {}, "currency": {}, "role": {}}


def test_what_comes_out_while_exploring_goes_to_the_rucksack(identify):
    s = {"items": {"700": pile(1)}, "item_slot_next": 10, "dungeon_run": {"instance": 101, "floors": ["a"], "floor": 0}}
    identify(s)
    assert s["items"]["800"]["bp"] == N.B.DUNGEON


def test_roles_need_room(identify):
    s = {"items": {"703": pile(1, 2)}, "roles_owned": [9998], "role_max_extra": -48}      # 角色栏剩 1，这一叠要出 2 个
    before = copy.deepcopy(s)
    assert identify(s)[0]["role"] == {} and s == before
    s["role_max_extra"] = -47
    assert identify(s)[0]["role"] == {"9998": 2} and not s["items"] and len(s["role_dupes"]["9998"]) == 2
