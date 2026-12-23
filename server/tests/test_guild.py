"""一个人的公会（services / modules guild）和定时换货的商店（market）。不依赖游戏数据，表是假的。"""
import json
import os
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import UID, Ctx                           # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_GUILD, C_MARKET, S_GUILD, S_MARKET   # noqa: E402
from server.modules import guild, market                           # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import guild as G                             # noqa: E402
from server.services import market as MK                           # noqa: E402
from server.services import quest as Q                             # noqa: E402

JST = timezone(timedelta(hours=9))
BC, MIRA, EARTH, MEDAL, TOKEN, STAR = 1, 16, 32, 86, 700, 1116


def level(group, lv, need, lock=0, skill=0, param=0):
    return {"_group": group, "_level": lv, "_lockLV": lock, "_needXP": need, "_skillID": skill, "_param": param, "_Count1": 50, "_XP1": 5000, "_Count16": 10000, "_XP16": 1000, "_Count32": 300, "_XP32": 600}


def cost(cur=0, n=0, token=0, m=0):
    return {"_currType": [cur], "_currAmount": [n], "_itemId": [token], "_itemAmount": [m]}


TABLES = {
    "guild_level": dict(enumerate([level(1, 1, 12000, param=1), level(1, 2, 0, param=2), level(2, 1, 2000, 1, 501), level(2, 2, 0, 1, 502), level(3, 1, 0, 2, 503), level(24, 1, 0, 1, 504)], 1)),
    "skill": {501: {"_note1": 1}, 504: {"_note1": 2}},
    "text_jp": {1: {"_text": "HPが4%上昇"}, 2: {"_text": "敵を倒した時、50%の確率で全セピスを3個獲得"}, **{i: {"_text": "役職%d" % n} for n, i in enumerate(G.LABELS, 1)}},
    "item": {STAR: {"_id": STAR, "_class": 0, "_type": 0, "_storage_stack": 9999}, TOKEN: {"_id": TOKEN, "_class": 0, "_type": 0, "_storage_stack": 9999}},
    "cost": {1: cost(MEDAL, 30), 2: cost(token=TOKEN, m=5), 3: cost(G.POINTS, 40)},
    "progressive_price": {n: {"MarketRefreshPrice": p} for n, p in enumerate((10, 20, -1), 1)},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def at(hour, minute=0, day=23):
    return datetime(2026, 12, day, hour, minute, tzinfo=JST)


@pytest.fixture
def call(monkeypatch):
    monkeypatch.setattr(MK, "_cache", {2: {"token": 0, "goods": [[STAR, 10, 1], [STAR, 5, 1]]}, 3: {"token": 0, "goods": [[STAR, 1, 3]]}, 4: {"token": TOKEN, "goods": [[STAR, 2, 2]]}})
    s, router, seen = {"currencies": {str(MIRA): 1100000, str(BC): 1000, str(EARTH): 1000}, "items": {}, "quests": {str(G.QUEST): {"status": Q.COMPLETED}}}, Router(), []
    guild.register(router)
    market.register(router)

    def send(cmd, *ints, strs=(), now=at(10), index=S_GUILD):
        legacy = {"team_power": lambda: 777, "guild_progress": lambda *a, **k: seen.append((a, k))}
        return router.dispatch(Ctx(FixedClock(now), s, design=Design(), legacy=legacy), Rpc.make(index, [[cmd], list(ints)], strs=[list(strs)]))
    send.s, send.seen = s, seen
    return send


def ints(rpc):
    return rpc.u32[0][0], list(rpc.u32[1])


def found(call):
    return call(273, 7, strs=["星の翼", "よろしく", "line"])


def money(s, t):
    v = s["currencies"].get(str(t), 0)
    return v[0] if isinstance(v, list) else v


def test_without_a_guild(call):
    assert ints(call(272)[0]) == (528, [0])
    assert [ints(call(cmd)[0]) for cmd in (278, 279, 274)] == [(65535, [605])] * 3 and call(306) == call(307) == []


def test_creating_costs_a_million_mira(call):
    out = found(call)
    assert [m.index for m in out] == [C_CURRENCY, C_GUILD, C_GUILD, C_GUILD] and money(call.s, MIRA) == 100000
    assert ints(out[1]) == (529, [6])
    info = json.loads(out[1].strs[0][0])
    assert (info["name"], info["ad_text"], info["QQ"], info["Area"], info["owner_uid"]) == ("星の翼", "よろしく", "line", 7, UID)
    assert info["rank_label"] == {str(n): "役職%d" % n for n in range(1, 7)}
    assert info["build"] == {"1": {"lv": 1, "xp": 0}, "2": {"lv": 1, "xp": 0}, "3": {"lv": 0, "xp": 0}, "24": {"lv": 1, "xp": 0}}      # 3 号要公会 2 级
    assert out[2].strs == (("1",),) and ints(out[3]) == (562, [1, 0])
    member, fill = map(json.loads, out[3].strs[0])
    assert member[UID]["rbp"] == 777 and fill[UID]["rank"] == G.MASTER
    assert call.seen == [((1, [1, 0, 1]), {})]


@pytest.mark.parametrize("change, name, errno", [({"quests": {}}, "星の翼", 606), ({"currencies": {str(MIRA): 999999}}, "星の翼", 606), ({}, "星", 607), ({}, "あ" * 11, 607)])
def test_cannot_create(call, change, name, errno):
    call.s.update(change)
    before = json.dumps(call.s)
    assert ints(call(273, 7, strs=[name, "", ""])[0]) == (65535, [errno]) and json.dumps(call.s) == before


def test_donating_levels_up_and_opens_buildings(call):
    found(call)
    out = call(281, 0, 1, BC, 2)
    assert ints(out[-1]) == (537, [0, 1, 1, 10000, 10000, 4]) and out[-1].strs == ((UID,),) and money(call.s, BC) == 900 and money(call.s, G.POINTS) == 200
    assert ints(call(281, 0, 1, BC, 1)[-1]) == (537, [0, 1, 2, 0, 5000, 3])                       # 表里最后一级，多出来的不留
    assert call.s["guild"]["builds"]["3"]["lv"] == 1 and call.s["guild"]["contribution"] == 15000
    assert call.seen[-1] == ((2, [1, 1, 1]), {"exp": 5000})
    assert ints(call(281, 0, 1, BC, 1)[-1]) == (65535, [613])                                      # 到顶了
    assert ints(call(281, 0, 2, EARTH, 2, MIRA, 1, BC, 0)[-1]) == (537, [0, 2, 2, 0, 2200, 0]) and call.seen[-1][1] == {"tech_exp": 2200}
    assert money(call.s, EARTH) == 400 and money(call.s, MIRA) == 90000


def test_six_donations_a_day_even_after_leaving(call):
    found(call)
    call(281, 0, 2, MIRA, 6)
    assert ints(call(281, 0, 2, MIRA, 1)[-1]) == (65535, [613])
    call(278)
    call.s["currencies"][str(MIRA)] = 2000000
    assert ints(found(call)[1]) == (529, [0])
    assert ints(call(272, now=at(7, day=24))[0])[1][-1] == 6


@pytest.mark.parametrize("args", [(0, 1, BC, 7), (0, 1, BC, 0), (0, 3, BC, 1), (0, 99, BC, 1), (0, 1, 48, 1), (0, 1, EARTH, 4), (0, 1, BC, 1, EARTH, 4), (0, 1, BC, 4, MIRA, 3), (1, 101, 5, 1), (0, 1)])
def test_refused_donations_change_nothing(call, args):
    found(call)
    before = json.dumps(call.s)
    assert ints(call(281, *args)[-1]) == (65535, [613]) and json.dumps(call.s) == before


def test_active_skills_are_limited_by_the_guild_level(call):
    found(call)
    assert ints(call(288, 2, 1)[0]) == (544, [2, 1]) and G.skills(Design(), call.s["guild"]) == [501] and G.sepith(Design(), call.s["guild"]) == []
    assert ints(call(288, 24, 1)[0]) == (65535, [600]) and ints(call(288, 3, 1)[0]) == (65535, [600]) and ints(call(288, 1, 1)[0]) == (65535, [600])
    assert ints(call(272)[0]) == (528, [1, 2, 6])
    assert ints(call(288, 2, 0)[0]) == (544, [2]) and ints(call(288, 24, 1)[0]) == (544, [24, 1])
    assert G.sepith(Design(), call.s["guild"]) == [(50, 3)]


def test_a_save_from_the_old_server(call):
    built = {"lv": 1, "xp": 0, "active": True}
    call.s["guild"] = {"uid": "g-local-1", "name": "旧", "ad_text": "", "updatetime": 1, "editTime": 0, "lv": 1, "builds": {"1": built, "2": built, "24": built, "23": built, "3": {**built, "lv": 0}}, "equip_builds": {}}
    out = call(272)
    assert ints(out[0]) == (528, [1, 2, 6]) and set(json.loads(out[0].strs[0][0])["build"]) == {"1", "2", "3", "24"}      # 1 级公会只能发动一项
    assert ints(call(281, 0, 1, BC, 1)[-1]) == (537, [0, 1, 1, 5000, 5000, 5]) and call.s["guild"]["contribution"] == 5000


def test_guild_achievements_only_go_up(monkeypatch):
    from server import legacy_bridge as LB
    conn, saves = LB.LegacyConn.__new__(LB.LegacyConn), []
    conn.state = {}
    cum = lambda c, key, n=1: c.state["achv_cum"].update({key: c.state["achv_cum"].get(key, 0) + n})
    monkeypatch.setitem(sys.modules, "achv", types.SimpleNamespace(bump=cum))
    monkeypatch.setitem(sys.modules, "quests", types.SimpleNamespace(persist=lambda c: saves.append(1)))
    conn._guild_progress(2, [3, 2, 1], exp=100)
    want = {"cum_guild_lv": 2, "cum_guild_tech2": 2, "cum_guild_tech3": 1, "cum_guild_exp": 100}
    assert conn.state["achv_cum"] == want
    conn._guild_progress(1, [1, 1])                                                                # 退会重建、再次同步
    assert conn.state["achv_cum"] == want and len(saves) == 1
    conn._guild_progress(2, [3, 2, 1], tech_exp=50)
    assert conn.state["achv_cum"] == {**want, "cum_guild_tech_exp": 50}


def test_texts_and_labels(call):
    found(call)
    out = call(308, 2, 9, strs=["新人歓迎", "id"])
    assert ints(out[0]) == (563, [2, 9]) and out[0].strs == (("新人歓迎", "id"),)
    out = call(308, 3, strs=["今日の連絡"])
    assert ints(out[0]) == (563, [3, int(at(10).timestamp())]) and call.s["guild"]["comment"] == "今日の連絡"
    assert ints(call(308, 3, strs=["あ" * 201])[0]) == (65535, [610])
    labels = list("一二三四五六")
    assert call(291, strs=labels)[0].strs == (tuple(labels),) and json.loads(call(272)[0].strs[0][0])["rank_label"]["6"] == "六"
    assert ints(call(291, strs=["一"])[0]) == (65535, [600])


def test_nobody_else(call):
    found(call)
    assert call(304, 0, strs=["星"])[0].strs == (("[]",),) and call(307)[1].strs == (("{}", "[]"),)
    assert ints(call(279)[0]) == (535, []) and not call.s["guild"] and G.skills(Design(), call.s["guild"]) == []


# ---- 商店 ----
def shops(out):
    return json.loads(out[0].strs[0][0])


def buy(call, shop, version, n, **k):
    return call(274, shop, version, n, 1, index=S_MARKET, **k)


def test_restocks_four_times_a_day(call):
    out = call(272, now=at(10), index=S_MARKET)
    assert ints(out[0]) == (528, [7201]) and set(shops(out)) == {"2", "4"}                         # 没有公会就没有公会商店
    assert shops(out)["4"]["costitem"] == TOKEN and shops(out)["2"]["refresh_count"] == 2
    version = shops(out)["2"]["version"]
    call.s["currencies"][str(MEDAL)] = 100
    got = buy(call, 2, version, 1)
    assert [m.index for m in got] == [C_BACKPACK, C_CURRENCY, C_MARKET] and ints(got[-1]) == (530, [2, 1, 1]) and money(call.s, MEDAL) == 70
    assert ints(buy(call, 2, version, 1)[-1]) == (65535, [141])                                    # 卖完了
    stale = buy(call, 2, version, 2, now=at(12))                                                   # 换过货了：重发货单
    assert ints(stale[-1]) == (65535, [141]) and shops(stale)["2"]["m_Bitems"]["1"]["buy_limit"] == 1 and money(call.s, MEDAL) == 70
    assert ints(buy(call, 2, shops(stale)["2"]["version"], 1, now=at(12))[-1]) == (530, [2, 1, 1])


def test_refreshing_costs_more_each_time(call):
    version = shops(call(272, index=S_MARKET))["2"]["version"]
    call.s["currencies"][str(MEDAL)] = 30
    buy(call, 2, version, 1)
    out = call(273, 2, index=S_MARKET)
    one = json.loads(out[-1].strs[0][0])
    assert ints(out[-1]) == (529, [2]) and one["refresh_count"] == 1 and one["version"] > version and one["m_Bitems"]["1"]["buy_limit"] == 1
    call(273, 2, index=S_MARKET)
    assert money(call.s, BC) == 970 and ints(call(273, 2, index=S_MARKET)[-1]) == (65535, [141])
    assert shops(call(272, now=at(7, day=24), index=S_MARKET))["2"]["refresh_count"] == 2          # 6 点换日


def test_the_token_shop_takes_items(call):
    version = shops(call(272, index=S_MARKET))["4"]["version"]
    assert ints(buy(call, 4, version, 1)[-1]) == (65535, [141])
    from server.services import bag as B
    B.grant(call.s, B.Rules(Design()), TOKEN, 6, False, None, set())
    assert [m.index for m in buy(call, 4, version, 1)] == [C_BACKPACK, C_MARKET] and B.count(call.s, TOKEN, set()) == 1 and B.count(call.s, STAR, set()) == 2


def test_the_guild_shop_needs_a_guild(call):
    now = at(10)
    version = int(MK.restocks(now)[0].timestamp())
    call.s["currencies"][str(G.POINTS)] = 40
    assert ints(buy(call, 3, version, 1)[-1]) == (65535, [141]) and money(call.s, G.POINTS) == 40
    found(call)
    assert ints(buy(call, 3, version, 1)[-1]) == (530, [3, 1, 1]) and money(call.s, G.POINTS) == 0


def test_the_real_goods_are_well_formed():
    with open(MK.RULES, encoding="utf-8") as f:
        rows = {int(k): v for k, v in json.load(f)["shops"].items()}
    assert set(rows) == {2, 3, 4} and all(len(g) == 3 and min(g) > 0 for shop in rows.values() for g in shop["goods"])
