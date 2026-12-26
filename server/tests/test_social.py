"""只有自己的多人功能：好友、手帳的推荐人、聊天、排行榜，和等级同步。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx, uid_of                         # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_CHATROOM, C_FRIEND, C_LEVEL, C_RANKING, C_REFEREE, S_CHATROOM, S_FRIEND, S_LEVEL, S_RANKING, S_REFEREE   # noqa: E402
from server.modules import chatroom, friend, level, ranking, referee                  # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import guild as G                             # noqa: E402
from server.services import level as LV                            # noqa: E402
from server.tests.squad import ENERGY, LEVEL                       # noqa: E402

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone(timedelta(hours=9)))
ROLE = {"_levelGroup": 111, "_rarity": 3, "_avatarId": 0, "_roleGroup": 1}
TABLES = {"role": {201: ROLE, 302: {**ROLE, "_rarity": 4}}, "level": {111: {"_lvMin": 1, "_lvMax": 40}}}

UID = uid_of({})


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


@pytest.fixture
def call(monkeypatch):
    monkeypatch.setattr(friend.ST, "total", lambda design, s: 777)
    s = {"roles_owned": [201, 302], "role_dupes": {"201": ["role-local-201#1"]}, "role_lv": {"role-local-302": {"lv": 99, "xp": 7}, "role-local-201#1": {"lv": 5, "xp": 3}},
         "deploy_uids": ["gone", "role-local-302"], "player_lv": 12, "player_xp": 34, "player_name": "ロイド", "currencies": {"16": [5000, 0]}, "personal": {"icon": 9, "teamname": "支援課"}}
    router = Router()
    for module in (chatroom, friend, level, ranking, referee):
        module.register(router)

    def go(index, u32=(), strs=(), s32=(), seconds=0):
        ctx = Ctx(FixedClock(NOW + timedelta(seconds=seconds)), s, design=Design())
        return router.dispatch(ctx, Rpc.make(index, u32, (), s32, strs))
    go.s = s
    return go


def chat(call, cmd, last=0, *strs, **k):
    return call(S_CHATROOM, [[cmd], [last]], [list(strs)], **k)


def test_levels_cover_the_player_and_every_role_instance(call):
    count, body = call(S_LEVEL, [[256]])
    assert count.index == C_LEVEL and list(count.strs[0]) == ["1"] and list(body.u32[0]) == [512]
    got = json.loads(body.strs[0][0])["levels"]
    assert got[LV.PLAYER_UID] == {"id": 1, "type": 1, "uid": LV.PLAYER_UID, "lv": 12, "xp": 34} and got[LV.BRACER_UID]["type"] == 16
    assert {uid: (e["id"], e["lv"], e["xp"]) for uid, e in got.items() if e["type"] == 32} == {
        "role-local-201": (111, 1, 0), "role-local-302": (111, 40, 7), "role-local-201#1": (111, 5, 3)}      # 超过上限的钳住


def test_squad_level_update_carries_the_extra_number():
    """手游客户端多读 u32[1][0]，没有就抛越界、顶栏不刷新。"""
    index, u32, strs = LV.player_update({"player_lv": 6, "player_xp": 440})
    assert index == C_LEVEL and u32 == [[513], [0]]
    assert json.loads(strs[0][0]) == {"id": 1, "type": 1, "uid": LV.PLAYER_UID, "lv": 6, "xp": 440}


def test_squad_exp_levels_up_fills_ap_and_stops_at_the_top(monkeypatch):
    monkeypatch.setitem(TABLES, "energy", ENERGY)
    monkeypatch.setitem(TABLES, "level", LEVEL["level"])
    monkeypatch.setitem(TABLES, "level_ival", LEVEL["level_ival"])
    s = {"player_xp": 150, "energies": {"1": 7}}
    assert LV.gain(Design(), s, 49, 0) == [] and (s["player_lv"], s["player_xp"], s["energies"]["1"]) == (1, 199, 7)
    assert len(LV.gain(Design(), s, 1, 0)) == 1 and (s["player_lv"], s["player_xp"], s["energies"]["1"]) == (2, 0, 46)
    LV.gain(Design(), s, 5000, 0)
    assert (s["player_lv"], s["player_xp"], s["energies"]["1"]) == (3, 4700, 49)                      # 到顶了不再升


def test_friend_lists_are_empty_and_nobody_is_found(call):
    for cmd, reply, strs in ((273, 529, [[], []]), (274, 530, [[], []]), (342, 593, [["NIL"], []]), (338, 65535, [["139"], []])):
        out, = call(S_FRIEND, [[cmd], []], [["ティオ"]])
        assert (out.index, out.u32[0][0], [list(x) for x in out.strs]) == (C_FRIEND, reply, strs)


def test_own_profile(call):
    call.s[G.KEY] = {"name": "特務支援課"}
    out, = call(S_FRIEND, [[356], []], [[UID]])
    me = json.loads(out.strs[0][0])
    assert out.u32[0][0] == 594 and list(out.strs[1]) == ["NIL"]
    assert {k: me[k] for k in ("uid", "playername", "alv", "rid", "rlv", "rbp", "icon", "teamname", "gname")} == {
        "uid": UID, "playername": "ロイド", "alv": 12, "rid": 302, "rlv": 40, "rbp": 777, "icon": 9, "teamname": "支援課", "gname": "特務支援課"}
    assert call(S_FRIEND, [[356], []], [["someone"]])[0].u32[0][0] == 65535


def test_journal_gets_both_messages(call):
    data, done = call(S_REFEREE, s32=[[272], []], strs=[[]])
    assert (data.index, list(data.s32[0]), list(data.s32[1]), len(data.strs)) == (C_REFEREE, [786], [0], 2) and list(done.s32[0]) == [784]
    assert [list(x) for x in call(S_REFEREE, s32=[[337], []], strs=[["x"]])[0].s32] == [[65535], [139]]


def test_public_chat_echoes_new_messages_only_once(call):
    assert list(chat(call, 339)[0].strs[0]) == []
    out, = chat(call, 338, 0, " こんにちは ")
    first = json.loads(out.strs[0][0])
    assert (out.index, out.u32[0][0], first["msg"], first["name"], first["uid"]) == (C_CHATROOM, 769, "こんにちは", "ロイド", UID)
    second, = [json.loads(m) for m in chat(call, 338, first["time"], "あ" * 300)[0].strs[0]]
    assert second["time"] == first["time"] + 1 and len(second["msg"]) == 200              # 同一秒里的也递增
    assert list(chat(call, 339, second["time"])[0].strs[0]) == [] and len(chat(call, 339, first["time"])[0].strs[0]) == 1
    assert list(chat(call, 338, second["time"], "  ")[0].strs[0]) == []


def test_rooms_and_private_messages_have_nobody(call):
    assert list(chat(call, 304, 0, "1")[0].strs[0]) == ["NIL"] and [list(x) for x in chat(call, 305)[0].u32] == [[561], [0]]
    assert [chat(call, cmd, 0, "x", "y")[0].u32[1][0] for cmd in (273, 275, 336)] == [7018, 7108, 139]


def test_ranking_is_empty_but_has_the_first_row(call):
    out, = call(S_RANKING, [[272]], [[]], [[1]])
    assert (out.index, out.u32[0][0], list(out.s32[0]), list(out.strs[0])) == (C_RANKING, 528, [0, 0], ["{}"])      # 只有「最上位」那一条
