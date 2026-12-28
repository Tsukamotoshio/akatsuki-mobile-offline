"""地城进出（services/dungeon、modules/dungeon）：开一局、楼层信息、AP 在楼层建好时才扣、撤退、离开。不依赖游戏数据，表和楼层是假的。"""
import json
import os
import random
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_DUNGEON, C_ENERGY, C_GENERAL, S_DUNGEON              # noqa: E402
from server.modules import dungeon as N                            # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import dungeon as DG                          # noqa: E402
from server.services import dungeon_battle as DB                   # noqa: E402
from server.services.battle import ground                          # noqa: E402
from server.services import bag as B                               # noqa: E402
from server.services import dungeon_loot as DL                     # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services import schedule                               # noqa: E402
from server.tests.squad import LEVEL                               # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 24, 21, 0, tzinfo=JST)                   # 周二，业务日 11-24
NOW_TS = NOW.timestamp()

TABLES = {
    **LEVEL,
    "event_dungeon": {r["_id"]: r for r in ({"_id": 101, "_instanceId": 101, "_passLimit": "-1", "_bannerSortOrder": 1, "_banner2": 0},
                                             {"_id": 1001, "_instanceId": 1001, "_passLimit": "-1,-1,-1", "_bannerSortOrder": 1, "_banner2": 0})},
    "dgn_section_info": {101: {"_id": 101, "_ap_ticket": 5, "_resultId": 101, "_defalutCP": 50},
                         1001: {"_id": 1001, "_ap_ticket": 20, "_resultId": 1001, "_defalutCP": 25},
                         1002: {"_id": 1002, "_ap_ticket": 20, "_resultId": 1002, "_defalutCP": 25}},
    "mob_group": {501: {"_id": 501, "_mobClass": 0}, 503: {"_id": 503, "_mobClass": 2}},
    "role": {r: {"_id": r, "_spd": 10.0 + r % 10, "_hp": 50.0 * (r % 10), "_commonAtk": 8000 + r % 10} for r in (100107, 100108, 100113, 777)},
    "salvage_group": {101: {"_id": 101, "_skin": "obj005_01", "_prepareTrigger": 0}, 102: {"_id": 102, "_skin": "obj005_01", "_prepareTrigger": 0},
                      1012: {"_id": 1012, "_skin": "obj006_01", "_prepareTrigger": 0}, 1013: {"_id": 1013, "_skin": "obj005_01", "_prepareTrigger": 0}, 1006: {"_id": 1006, "_skin": "obj006_01", "_prepareTrigger": 56301}},
    "item": {30002: {"_id": 30002, "_class": 2, "_setting": 1, "_backpack_stack": 99, "_storage_stack": 99},
             30005: {"_id": 30005, "_class": 2, "_setting": 1, "_backpack_stack": 99, "_storage_stack": 99},
             200000123: {"_id": 200000123, "_class": 2, "_setting": 1, "_backpack_stack": 99, "_storage_stack": 99}},
    "trigger": {56301: {"_id": 56301, "_cItemEnabled": True, "_cItem1Id": 200000123, "_cItem1Val": 1, "_cItem1Backpack": 1,
                        "_cItem2Id": 0, "_cItem2Val": 0, "_cItem3Id": 0, "_cItem3Val": 0}},
    "item_setting": {1: {"_backpack_group": 1}},
    "giftbox": {5004: {"_typeData": [1], "_pidData": [32], "_amountData": [4], "_id": 5004},
                5005: {"_typeData": [1, 1], "_pidData": [32, 33], "_amountData": [2, 7], "_id": 5005}},
    "cron": {0: {"_action": 3, "_intargs": [101, 24, 0, 0], "_wday": "1,2,3,4,5,6,7", "_year": "", "_month": "", "_day": ""}},
    "energy": {t: {"_energyDefault": d, "_energyCapDefault": c, "_energyAutoFillType": 0, "_energyAutoFillParam": p}
               for t, (d, c, p) in {1: (40, 40, "360"), 16: (8, 8, "3600"), 17: (3, 3, "3600"), 256: (3, 3, "21600"), 4096: (10, 10, "900")}.items()},
}
FLOORS = {"sections": {"101": {"pool": ["20001_00000"], "boss": "20002_00000"},
                       "1001": {"pool": ["30001_00001", "30001_00002"], "boss": "30002_00000"}},
          "floors": {"20001_00000": {"born": 10500101, "interacts": [[10100226, 1, 501, "empty", []], [10400155, 4, 0, "obj036_01", ["0", "1", ""]],
                                                                    [10300001, 3, 0, "obj018_01", []], [10200125, 2, 101, "obj005_01", ["0"]],
                                                                    [10200999, 2, 1006, "obj006_01", ["0"]], [10600151, 6, 101, "empty", ["0"]],
                                                                    [10700114, 7, 0, "obj006_01", []], [10700236, 7, 0, "empty", []]]},
                     "20002_00000": {"born": 0, "interacts": [[10100133, 1, 503, "empty", []], [10400195, 4, 0, "obj036_01", []]]},
                     "30001_00001": {"born": 10500160, "interacts": []}, "30001_00002": {"born": 10500170, "interacts": []},
                     "30002_00000": {"born": 10500180, "interacts": []}},
          "groups": {"501": 777, "503": 777}}
RULES = {"501": {"enemies": [[100108, 3]], "lv": 5}, "503": {"enemies": [[100107, 2], [100113, 1]], "lv": 10}}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


D = Design()


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    picked = {"event_dungeon": []}
    monkeypatch.setattr(schedule, "config", lambda: {**schedule.DEFAULTS, **picked})
    monkeypatch.setattr(DG, "floors", lambda path=None: FLOORS)
    monkeypatch.setattr(DB, "rules", lambda path=None: RULES)
    return picked


def state(ap=40):
    return {"energies": {"1": ap}, "energy_cycle": {}}


def test_start_picks_a_normal_variant_then_the_boss_floor_and_only_checks_ap():
    s = state()
    run = DG.start(D, FLOORS, s, EN.Rules(D), 101, 101, NOW.date(), NOW_TS, random.Random(1))
    assert run == {"instance": 101, "section": 101, "floors": ["20001_00000", "20002_00000"], "floor": 0, "ap": 5, "paid": False}
    assert s["energies"] == {"1": 40}                                                           # 进本时不扣


def test_start_refuses_closed_events_unknown_sections_and_too_little_ap(setup):
    for instance, section in ((1001, 1001), (101, 1001), (101, 999)):                         # 1001 没开；101 没有 1001 这个难度；没有这个 section
        with pytest.raises(DG.Refused) as e:
            DG.start(D, FLOORS, state(), EN.Rules(D), instance, section, NOW.date(), NOW_TS, random.Random(1))
        assert e.value.code == DG.ERR_ENTER
    setup["event_dungeon"] = [1001]
    with pytest.raises(DG.Refused) as e:
        DG.start(D, FLOORS, state(ap=19), EN.Rules(D), 1001, 1001, NOW.date(), NOW_TS, random.Random(1))
    assert e.value.code == DG.ERR_AP


def test_floor_json_has_the_keys_the_client_reads():
    run = {"instance": 101, "section": 101, "floors": ["20001_00000", "20002_00000"], "floor": 0, "ap": 5, "paid": False}
    assert json.loads(DG.floor_json(FLOORS, run)) == {"1": "101", "2": "0", "3": "20001_00000", "4": "1", "6": [], "7": [], "12": "0", "38": [],
                                                      "99": "10500101"}
    last = json.loads(DG.floor_json(FLOORS, dict(run, floor=1)))
    assert last["12"] == "1" and last["2"] == "1" and "99" not in last                          # 头目层；没有出生点就不给 99


def test_pay_charges_once_and_refuses_when_the_ap_is_gone():
    s = dict(state(), dungeon_run={"instance": 101, "section": 101, "floors": ["a", "b"], "floor": 0, "ap": 5, "paid": False})
    assert len(DG.pay(s, EN.Rules(D), NOW_TS)) == 1 and s["energies"]["1"] == 35 and s["dungeon_run"]["paid"]
    assert DG.pay(s, EN.Rules(D), NOW_TS) == [] and s["energies"]["1"] == 35
    poor = dict(state(ap=3), dungeon_run=dict(s["dungeon_run"], paid=False))
    with pytest.raises(DG.Refused):
        DG.pay(poor, EN.Rules(D), NOW_TS)
    assert DG.pay(state(), EN.Rules(D), NOW_TS) == []                                          # 没有进行中的一局


def test_team_json_marks_every_member_resumed_with_the_section_cp():
    team = [[{"id": 201, "uid": "role-local-201", "crafts": [1]}], [{"id": 202, "uid": "role-local-202"}]]
    got = json.loads(DG.team_json(D, {"section": 101}, team))
    assert got == [[{"id": 201, "uid": "role-local-201", "crafts": [1], "resume": True, "attribute": {"5": 50.0}}],
                   [{"id": 202, "uid": "role-local-202", "resume": True, "attribute": {"5": 50.0}}]]
    assert "resume" not in team[0][0]                                                          # 不改旧实现给的原型
    assert json.loads(DG.team_json(D, {"section": 101}, [[], []])) == [[], []]


def test_retreat_reply_is_eight_ints_and_four_strings():
    ints, strs = DG.retreat_reply(D, {"section": 101})
    assert ints == [101, 101, DG.RETREAT, 0, 0, 0, 0, 0] and strs[0] == "D" and strs[2:] == ["", ""]
    assert json.loads(strs[1])["91"] == {} and json.loads(strs[1])["60"] == []
    assert DG.retreat_reply(D, None)[0][:3] == [0, 0, DG.RETREAT]


S_MAX_HP, S_MAX_EP = 2, 4


class Fights:
    """记下开的战斗。"""
    def __init__(self, busy=False):
        self.battles, self.busy = [], busy

    def battle(self, ctx, spec):
        self.battles.append((spec["mob"], spec))
        return not self.busy


def call(session, cmd, args=(), fights=None, events=None):
    router = Router()
    N.register(router, rng=random.Random(1))
    fights = fights if fights is not None else Fights()
    ctx = Ctx(FixedClock(NOW), session, design=D, events=events)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(N, "roles", lambda design, s, members: [{"id": rid, "uid": uid} for rid, uid in members])
        patch.setattr(N.BF, "begin", fights.battle)
        return router.dispatch(ctx, Rpc.make(S_DUNGEON, s32=[[cmd], list(args)], strs=[[]]))


def test_routes_enter_begin_trigger_retreat_exit():
    s = state()
    [enter] = call(s, 0, (101, 101))
    assert enter.index == C_DUNGEON and enter.s32 == ((256,), (101, 0, 0)) and json.loads(enter.strs[0][0])["3"] == "20001_00000"
    assert json.loads(enter.strs[0][1])[0][0]["uid"] == "role-local-201"                         # 第二段是出战队伍
    assert s["dungeon_run"]["paid"] is False and s["energies"]["1"] == 40
    [energy] = call(s, 22)
    assert energy.index == C_ENERGY and s["energies"]["1"] == 35                                  # 楼层建好（22）才扣，不回应答
    assert call(s, 22) == [] and s["energies"]["1"] == 35                                         # 下一层又发 22，不重复扣
    [started] = call(s, 18, (1,))
    assert started.s32 == ((276,), ()) and s["energies"]["1"] == 35                               # 重连的 18 只回 276
    [buffs] = call(s, 33)
    assert buffs.s32 == ((289,), ()) and buffs.strs == (("",),)
    [reward] = call(s, 7)
    assert reward.s32[0] == (259,) and reward.s32[1][:3] == (101, 101, DG.RETREAT)
    [left] = call(s, 5)
    assert left.s32 == ((261,), ()) and not s.get("dungeon_run")


def test_begin_trigger_without_enough_ap_replies_the_error_and_keeps_the_unpaid_run():
    s = state()
    call(s, 0, (101, 101))
    s["energies"]["1"] = 3                                                                      # 进本之后 AP 被改少了
    [err] = call(s, 22)
    assert err.s32 == ((2457,), (DG.ERR_AP,)) and s["energies"]["1"] == 3
    assert s["dungeon_run"]["paid"] is False                                                    # 一局留着，撤退还报得出 section
    [buffs] = call(s, 33)
    assert buffs.s32 == ((289,), ()) and buffs.strs == (("",),)
    [reward] = call(s, 7)
    assert reward.s32[1][:2] == (101, 101)


def test_floors_file_missing_or_broken_is_empty_and_not_cached(tmp_path, monkeypatch):
    monkeypatch.undo()                                                                          # 用真的 floors()
    path = str(tmp_path / "floors.json")
    assert DG.floors(path) == {"sections": {}, "floors": {}}
    (tmp_path / "floors.json").write_text("{", encoding="utf-8")
    assert DG.floors(path) == {"sections": {}, "floors": {}}
    (tmp_path / "floors.json").write_text(json.dumps(FLOORS), encoding="utf-8")
    assert DG.floors(path) == FLOORS                                                            # 生成之后不用重启


def test_refused_enter_replies_the_error_and_starts_nothing():
    s = state(ap=1)
    [err] = call(s, 0, (101, 101))
    assert err.s32 == ((2457,), (DG.ERR_AP,)) and "dungeon_run" not in s
    [err] = call(state(), 0, (1001, 1001))
    assert err.s32 == ((2457,), (DG.ERR_ENTER,))


def test_battle_spec_uses_the_configured_lineup_then_the_placeholder():
    spec = DB.spec(D, 503, 10100133, RULES, FLOORS["groups"], 1)
    assert spec["roles"] == [100107, 100107, 100113] and spec["lv"] == 10 and spec["cls"] == 2 and spec["scene"] == 1
    assert spec["uids"] == ["10100133", "10100133-1", "10100133-2"]
    placeholder = DB.spec(D, 501, 9, {}, FLOORS["groups"], 1)
    assert placeholder["roles"] == [777] and placeholder["lv"] == 1                              # 没配编成：占位 × 1、Lv1
    assert DB.spec(D, 999, 9, RULES, FLOORS["groups"], 1) is None                                # 不认识的组
    assert DB.spec(D, 501, 9, {"501": {"enemies": [[123, 1]], "lv": 1}}, {}, 1) is None         # 角色行不存在


def test_interaction_follows_the_kind_table_and_the_floor_data():
    run = {"instance": 101, "section": 101, "floors": ["20001_00000", "20002_00000"], "floor": 0, "ap": 5, "paid": True}
    assert DG.interaction(FLOORS, run, 10100226, DG.MOB) == "battle"
    assert DG.interaction(FLOORS, run, 10400155, DG.ENTRANCE) == "next"
    assert DG.interaction(FLOORS, run, 10300001, DG.GATE) == "open"
    assert DG.interaction(FLOORS, run, 10200125, DG.SALVAGE) == "salvage"
    assert DG.interaction(FLOORS, dict(run, opened=["0:10200125"]), 10200125, DG.SALVAGE) == "ignore"   # 这一局这层开过了
    assert DG.interaction(FLOORS, run, 10100226, DG.SALVAGE) == "ignore"                        # Kind 和这层的数据对不上
    assert DG.interaction(FLOORS, run, 10100133, DG.MOB) == "ignore"                            # 不在这一层
    assert DG.interaction(FLOORS, None, 10100226, DG.MOB) == "ignore"
    assert DG.interaction(FLOORS, dict(run, floor=1), 10400195, DG.ENTRANCE) == "clear"         # 最后一层的出口是通关
    assert DG.interaction(FLOORS, dict(run, floor=1, cleared=True), 10400195, DG.ENTRANCE) == "ignore"   # 通关之后什么都不处理


def test_a_sealed_gate_opens_when_the_floor_is_swept(monkeypatch):
    mob = lambda uid: [uid, 1, 501, "empty", []]
    data = {"sections": {}, "floors": {"f": {"born": 0, "interacts": [mob(1), mob(2), [3, 3, 0, "obj018_01", ["0", "0", "0", "0"]], [4, 3, 0, "obj018_01", ["0", "0", "1", "0"]]]}}}
    monkeypatch.setattr(DG, "floors", lambda path=None: data)
    s, sent, later = {"dungeon_run": {"section": 101, "floors": ["f"], "floor": 0}}, [], []
    assert (DG.interaction(data, s["dungeon_run"], 3, DG.GATE), DG.interaction(data, s["dungeon_run"], 4, DG.GATE)) == ("ignore", "open")

    class Ctx:
        state, put, put_work = staticmethod(s.get), staticmethod(s.__setitem__), staticmethod(s.update)
        work = staticmethod(lambda keys: {key: s.get(key) for key in keys})
        after = staticmethod(lambda seconds, fn: later.append(fn))
        attempt = staticmethod(lambda what, fn, *args: fn(*args))
        send = staticmethod(lambda index, s32, strs: sent.append(s32))
        design = Design()

    def beat(uid):
        sent.clear()
        N.battle_over(Ctx, {"source": "dungeon", "mob": uid, "group": 501, "roles": []}, {}, "won", {})
        N.battle_closed(Ctx, {"source": "dungeon", "mob": uid}, {"how": "won"})
        later.pop()(Ctx)
        return [args for (cmd, *_), args in sent if cmd == 258]
    assert beat(1) == [] and not s["dungeon_run"].get("opened")
    assert beat(2) == [[3, 3, 0, 1]] and s["dungeon_run"]["opened"] == ["0:3"]                 # 重连时按 opened 还原
    assert DG.interaction(data, s["dungeon_run"], 3, DG.GATE) == "open"                           # 推送漏了，点一下也能开


def test_routes_mob_battle_next_floor_and_leaving():
    s, fights = {**state(), "battle_condition": {"a": {"1": 37}}, "dungeon_mob_done": {"x": ["1"]}, "dungeon_ko": 1}, Fights()
    call(s, 0, (101, 101), fights)
    assert not any(s[key] for key in ("battle_condition", "dungeon_mob_done", "dungeon_ko"))            # 上一局、上一场的不带进来
    s["battle_condition"] = {"a": {"1": 50}}
    [reply] = call(s, 2, (10100226, 1, 30, 51, 4), fights)
    assert reply.s32 == ((258,), (10100226, 1, 0, 1)) and fights.battles[0][0] == 10100226 and fights.battles[0][1]["roles"] == [100108] * 3
    assert fights.battles[0][1]["source"] == "dungeon" and fights.battles[0][1]["cp"] == 50
    [busy] = call(s, 2, (10100226, 1, 30, 51, 4), Fights(busy=True))
    assert busy.s32 == ((2457,), (DG.ERR_INTERACT,)) and busy.strs == (("10100226",),)          # 正在打：只解锁这个 uid 的输入
    opened, nxt = call(s, 2, (10400155, 4, 51, 41), fights)
    assert opened.s32 == ((258,), (10400155, 4, 0, 1)) and nxt.s32 == ((257,), (1, 101))
    assert json.loads(nxt.strs[0][0])["3"] == "20002_00000" and s["dungeon_run"]["floor"] == 1 and s["battle_condition"]                    # 下一层：血量接着用
    *_, result, _ = call(s, 2, (10400195, 4, 0, 0), fights)
    assert result.s32[0] == (259,) and result.s32[1][2] == 1 and s["dungeon_run"]["floor"] == 1    # 最后一层的出口：通关结算
    s["items"] = {"112": {"a": 2, "slot": 1, "bp": 2}, "7": {"a": 1, "slot": 2, "bp": 2}}
    assert [r.index for r in call(s, 5, (), fights)] == [C_BACKPACK, C_DUNGEON]
    assert not s["dungeon_run"] and not s["battle_condition"] and list(s["items"]) == ["7"]            # 古ぼけた鍵收回


def test_a_key_left_from_a_run_cut_off_after_the_clear_does_not_reach_the_next_run():
    s = {**state(), "items": {"112": {"a": 2, "slot": 1, "bp": 2}, "7": {"a": 1, "slot": 2, "bp": 2}}}
    s["dungeon_run"] = {"instance": 101, "section": 101, "floors": ["20001_00000"], "floor": 0, "cleared": True}
    assert C_BACKPACK in [r.index for r in call(s, 0, (101, 101))]
    assert list(s["items"]) == ["7"] and not s["dungeon_run"].get("cleared")


CHESTS = {"chests": {"20001_00000/10200125": {"items": {"30002": 2}}}, "salvage": {"102": {"items": {"30002": 1, "30005": 1}}},
          "tiers": {"obj005_01": "normal", "obj007_01": "high"},
          "pools": {"normal": [{"table": "giftbox", "by_difficulty": [5004, 5005, 5006]}],
                    "high": [{"table": "giftbox", "by_difficulty": [5006, 5006, 5006]}, {"table": "itemdrop", "by_difficulty": [29057, 29058, 29058]}],
                    "keyed": [{"table": "itemdrop", "by_difficulty": [29058, 29058, 29058]}] * 2},
          "break_box": {"table": "giftbox", "by_difficulty": [5004, 5005, 5006]}, "bc_giftbox": 200010058,
          "anchor_models": {"empty": "obj005_01"}}


class FakeRewards:
    """giftbox 组 → 七曜石（数量 = 组号个位），itemdrop 组 → 物品（物品号 = 组号）。"""
    def resolve(self, gid, force=None):
        return {"currency": {32: gid % 10}, "items": {}, "roles": {}} if force == 1 else {"currency": {}, "items": {gid: 1}, "roles": {}}


def test_chest_contents_come_from_the_data_then_the_tier_pools():
    plain, gold, keyed = {"_skin": "obj005_01"}, {"_skin": "obj007_01"}, {"_skin": "obj006_01", "_prepareTrigger": 57009}
    assert DL.chest(CHESTS, FakeRewards(), "20001_00000", 10200125, 101, plain, 1, random.Random(0)) == {"currency": {}, "items": {30002: 2}}
    assert DL.chest(CHESTS, FakeRewards(), "20002_00000", 10200112, 102, plain, 1, random.Random(0)) == {"currency": {}, "items": {30002: 1, 30005: 1}}
    assert DL.chest(CHESTS, FakeRewards(), "x", 1, 999, plain, 2, random.Random(0)) == {"currency": {32: 5}, "items": {}}              # 普通档，难度 2
    assert DL.chest(CHESTS, FakeRewards(), "x", 1, 999, gold, 1, random.Random(0)) == {"currency": {32: 6}, "items": {29057: 1}}      # 高档
    assert DL.chest(CHESTS, FakeRewards(), "x", 1, 999, keyed, 1, random.Random(0)) == {"currency": {}, "items": {29058: 2}}          # 钥匙档不看模型
    assert DL.chest(CHESTS, FakeRewards(), "x", 1, 999, {"_skin": "obj999_01"}, 1, random.Random(0)) == {"currency": {}, "items": {}}  # 没配的模型
    assert DL.chest(CHESTS, FakeRewards(), "x", 1, 999, plain, 0, random.Random(0))["currency"] == {32: 4}                          # 难度夹在 1–3
    assert DL.chest(CHESTS, FakeRewards(), "x", 1, 999, plain, 4, random.Random(0))["currency"] == {32: 6}


def test_bc_water_rises_until_a_hit_and_the_nineteenth_is_certain():
    class Never:
        def randrange(self, n):
            return n - 1
    s = {}
    assert [DL.bc_roll(s, Never()) for _ in range(19)] == [0] * 18 + [DL.BC_AMOUNT] and s[DL.WATER] == 0
    class Always:
        def randrange(self, n):
            return 0
    s = {DL.WATER: 3}
    assert DL.bc_roll(s, Never()) == 0 and s[DL.WATER] == 4
    assert DL.bc_roll(s, Always()) == DL.BC_AMOUNT and s[DL.WATER] == 0
    assert DL.WATER in N.SAVE_KEYS                                                              # 水位跨重启保留


def test_a_box_and_enemies_moved_from_the_pc_give_their_own_giftboxes(monkeypatch):
    sid = str(DG.find(FLOORS, {"floors": ["20001_00000"], "floor": 0}, 10600151, DG.BREAK_BOX)[2])
    moved = {**FLOORS, "boxes": {sid: 5005}, "groups": {"900": {"enemies": [[5004, 3]], "lv": 30, "gift": True}}}
    monkeypatch.setattr(DG, "floors", lambda path=None: moved)
    monkeypatch.setattr(DL, "rules", lambda path=None: CHESTS)
    monkeypatch.setattr(DL, "bc_roll", lambda s, rng: 0)
    s = dict(state(), items={}, item_slot_next=1, currencies={}, dungeon_bc_water=0)
    call(s, 0, (101, 101))
    assert call(s, 2, (10600151, 6, 0, 0))[0].strs == (("1", "2", "5005"),)
    held, reward = lambda: {k: v[0] for k, v in s["currencies"].items()}, {"items": {}, "sepiths": {}}
    assert held() == {"32": 2, "33": 7}
    ctx = Ctx(FixedClock(NOW), s, design=D)
    N.battle_over(ctx, {"source": "dungeon", "mob": 10100226, "group": 900, "roles": [5004] * 3}, {}, "won", reward)
    ctx.commit()
    assert held() == s["dungeon_run"]["loot"]["currency"] == {"32": 14, "33": 7} and list(reward["sepiths"].values()) == [12]


def test_items_that_do_not_fit_in_the_rucksack_are_not_given():
    s = {"items": {}, "item_slot_next": 1}
    full = dict(s, items={"30005@%d" % i: {"a": 99, "bp": B.DUNGEON, "slot": i} for i in range(1, 21)}, item_slot_next=21)
    got = {"currency": {33: 5}, "items": {30002: 2}}
    res = DL.give(D, s, got)
    assert res["given"] == got and len(res["changes"]) == 1 and s["items"]["30002"]["bp"] == B.DUNGEON   # 进リュック
    res = DL.give(D, full, got)
    assert res["given"] == {"currency": {33: 5}, "items": {}} and res["changes"] == []              # リュック满了：物品拿不到，货币照给


def test_route_opens_a_chest_once_and_skips_keyed_ones(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: CHESTS)
    s = dict(state(), items={}, item_slot_next=1, currencies={}, dungeon_bc_water=0)
    call(s, 0, (101, 101))
    salvage, opened, bag, *rest = call(s, 2, (10200125, 2, 56, 53))
    assert salvage.s32 == ((515,), (10200125,)) and salvage.strs[0][0] == "101"
    assert json.loads(salvage.strs[0][1])["item"] == {"30002": 2} and salvage.strs[0][2] == ""            # 不弹探索技能选择
    assert opened.s32 == ((258,), (10200125, 2, 1, 1)) and bag.index == C_BACKPACK
    assert s["dungeon_run"]["opened"] == ["0:10200125"] and s["dungeon_bc_water"] in (0, 1)
    [again] = call(s, 2, (10200125, 2, 56, 53))
    assert again.s32 == ((2457,), (DG.ERR_INTERACT,))                                               # 开过了
    [keyed] = call(s, 2, (10200999, 2, 0, 0))
    assert keyed.s32 == ((2457,), (DG.ERR_INTERACT,)) and "0:10200999" not in s["dungeon_run"]["opened"]


def test_route_breaks_a_box_once_and_shows_sepith_or_bc(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: CHESTS)
    s = dict(state(), items={}, item_slot_next=1, currencies={}, dungeon_bc_water=0)
    call(s, 0, (101, 101))
    monkeypatch.setattr(DL, "bc_roll", lambda s, rng: 0)
    broke, update = call(s, 2, (10600151, 6, 0, 0))
    assert broke.s32 == ((278,), (10600151, 6, 1, 1)) and broke.strs == (("1", "2", "5004"),)      # 难度 1 → 5004，显示七曜石
    assert update.index != C_DUNGEON and s["currencies"]["32"][0] == 4
    [again] = call(s, 2, (10600151, 6, 0, 0))
    assert again.s32 == ((278,), (10600151, 6, 1, 1)) and again.strs[0][:2] == ("1", "4")          # 打碎过了：成功、空，不给东西
    assert s["currencies"]["32"][0] == 4
    s2 = dict(state(), items={}, item_slot_next=1, currencies={}, dungeon_bc_water=0)
    call(s2, 0, (101, 101))
    monkeypatch.setattr(DL, "bc_roll", lambda s, rng: DL.BC_AMOUNT)
    broke, *_ = call(s2, 2, (10600151, 6, 0, 0))
    assert broke.strs == (("1", "5", "200010058"),)                                                # 中了 BC：显示 BC


def test_keyed_chest_takes_the_key_and_gives_the_keyed_tier(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: CHESTS)
    monkeypatch.setattr(DL, "bc_roll", lambda s, rng: 0)
    only_storage = dict(state(), items={"200000123": {"a": 1, "bp": B.STORAGE, "slot": 1}}, item_slot_next=2, currencies={}, dungeon_bc_water=0)
    call(only_storage, 0, (101, 101))
    [refused] = call(only_storage, 2, (10200999, 2, 0, 0))
    assert refused.s32 == ((2457,), (DG.ERR_INTERACT,)) and only_storage["items"]["200000123"]["a"] == 1   # 条件只认リュック里的
    s = dict(state(), items={"200000123": {"a": 1, "bp": B.STORAGE, "slot": 1}, "200000123@2": {"a": 1, "bp": B.DUNGEON, "slot": 2}},
             item_slot_next=3, currencies={}, dungeon_bc_water=0)
    call(s, 0, (101, 101))
    salvage, opened, bag, *_ = call(s, 2, (10200999, 2, 0, 0))
    assert salvage.s32 == ((515,), (10200999,)) and opened.s32 == ((258,), (10200999, 2, 1, 1)) and bag.index == C_BACKPACK
    assert s["items"]["200000123"]["a"] == 1 and "200000123@2" not in s["items"]                   # 扣的是リュック那把，倉庫的不动
    assert "0:10200999" in s["dungeon_run"]["opened"]
    assert DL.keys(D, D.row("salvage_group", 1006)) == [(200000123, 1, 1)] and DL.keys(D, D.row("salvage_group", 101)) == []


def test_keyed_chest_does_not_take_the_key_when_the_loot_does_not_fit(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: dict(CHESTS, salvage={"1006": {"items": {"30002": 1}}}))
    monkeypatch.setattr(DL, "bc_roll", lambda s, rng: 0)
    full = {"30005@%d" % i: {"a": 99, "bp": B.DUNGEON, "slot": i} for i in range(1, 20)}
    s = dict(state(), items={**full, "200000123@20": {"a": 2, "bp": B.DUNGEON, "slot": 20}}, item_slot_next=21, currencies={},
             dungeon_bc_water=0)
    call(s, 0, (101, 101))
    [refused] = call(s, 2, (10200999, 2, 0, 0))
    assert refused.s32 == ((2457,), (DG.ERR_INTERACT,)) and s["items"]["200000123@20"]["a"] == 2
    assert "0:10200999" not in (s["dungeon_run"].get("opened") or [])


def test_anchor_chests_follow_the_anchor_model_or_the_section_config():
    run = {"instance": 101, "section": 101, "floors": ["20001_00000", "20002_00000"], "floor": 0}
    got = DL.anchor_chests(D, dict(CHESTS, salvage={"101": {}}), FLOORS, run, random.Random(1))
    assert got == [[10700114, 2, 1012, "obj006_01", []], [10700236, 2, 102, "obj005_01", []]]   # 101 单独配了内容，不拿来刷
    assert DL.anchor_chests(D, CHESTS, FLOORS, dict(run, floor=1), random.Random(1)) == []      # 头目层不刷
    one = DL.anchor_chests(D, dict(CHESTS, anchors={"101": {"salvage": 1006, "count": 1}}), FLOORS, run, random.Random(1))
    assert len(one) == 1 and one[0][2] == 1006 and one[0][0] in (10700114, 10700236)
    every = DL.anchor_chests(D, dict(CHESTS, anchors={"101": {"salvage": 1006}}), FLOORS, run, random.Random(1))
    assert [it[2] for it in every] == [1006, 1006]                                                # 不写 count：每个锚点都刷


def test_entering_puts_anchor_chests_in_the_floor_info_and_they_open(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: CHESTS)
    monkeypatch.setattr(DL, "bc_roll", lambda s, rng: 0)
    s = dict(state(), items={}, item_slot_next=1, currencies={}, dungeon_bc_water=0)
    [enter] = call(s, 0, (101, 101))
    dynamic = json.loads(enter.strs[0][0])["6"]
    assert {"21": "10700114", "22": "1012", "23": "2", "24": "10700114"} in dynamic and len(dynamic) == 2
    salvage, opened, *_ = call(s, 2, (10700114, 2, 0, 0))
    assert salvage.s32 == ((515,), (10700114,)) and opened.s32 == ((258,), (10700114, 2, 1, 1))


def test_the_keys_of_a_run_are_given_once_per_run_and_taken_back(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: {**CHESTS, "start": {"101": {"112": 3}}})
    s = dict(state(), items={}, item_slot_next=1)
    keys = lambda: sum(rec["a"] for key, rec in s["items"].items() if key.split("@")[0] == "112")
    for _ in range(2):                                                                         # 没离开又进一次：上一局的先收回
        assert C_BACKPACK in [r.index for r in call(s, 0, (101, 101))] and keys() == 3
    call(s, 5)
    assert keys() == 0


def test_next_floor_replaces_the_anchor_chests(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: CHESTS)
    s = dict(state(), items={}, item_slot_next=1, currencies={}, dungeon_bc_water=0)
    call(s, 0, (101, 101))
    assert len(s["dungeon_run"]["dynamic"]) == 2
    _, nxt = call(s, 2, (10400155, 4, 51, 41))
    assert json.loads(nxt.strs[0][0])["6"] == [] and s["dungeon_run"]["dynamic"] == []          # 头目层不刷


def test_waves_follow_the_next_group_and_are_booked_as_one():
    TABLES["mob_group"].update({901: {"_nextMobGroup": 902}, 902: {"_nextMobGroup": 0}})
    lineups = {"901": {"enemies": [[100108, 1]], "lv": 3}, "902": {"enemies": [[100108, 2]], "lv": 5}}
    first, second = DB.waves(D, 901, "s", lineups, {}, 7)
    assert (first["uids"], first["lv"], second["uids"], second["lv"], second["group"]) == (["s"], 3, ["s.2", "s.2-1"], 5, 902)
    both = DB.whole([first, second])
    assert both["roles"] == [100108] * 3 and (both["group"], both["lv"]) == (901, 3) and first["uids"] == ["s"]
    assert DB.waves(D, 555, "s", lineups, {}, 7) == []


@pytest.mark.parametrize("text, said", [
    ("戦闘相手：クロエ", {}),
    ("※このバトルはBCで復活できません", {"continue": False}),
    ("※この戦闘はBCによる復活機能は使用できません。\n※第二試合の戦闘中は、敵はプレイヤーキャラクターが使用したシールド状態を無視します。", {"continue": False, "pierce": 2}),
    ("※２回目の戦闘にて、敵は味方に所持してるダメージ無効系のバフを無視します。", {"pierce": 2}),
    ("※2回目の戦闘にて、敵は味方に付与されているダメージ無効系のバフを無視します。", {"pierce": 2}),
    ("※戦闘にて、敵は味方に所持してるダメージ無効系のバフを無視します。", {"pierce": 1}),
    ("※風属性以外の属性に耐性があります", {"only": 4}),
    ("敵は物理ダメージに耐性を持ち\n敵が攻撃する際に、50％の確率で味方の防御または反射を無視する！", {"pierce": 1, "odds": 50, "tough": 7}),
    ("敵は魔法ダメージに耐性を持ち", {"tough": 9}),
])
def test_rules_written_in_the_stage_text(text, said):
    assert DB.stage_rules(text) == {"continue": True, "pierce": 0, "odds": 100, "only": 0, "tough": 0, **said}


def test_story_lineups_are_well_formed(monkeypatch):
    monkeypatch.undo()                                                                          # 用真的 rules()
    groups = DB.rules(DB.STORY)
    assert groups and all(e["lv"] > 0 and e["enemies"] and all(n > 0 for _, n in e["enemies"]) for e in groups.values())
    assert {int(t): e["hp"] for t, e in groups.items() if e.get("hp")} == {**dict.fromkeys(range(60003, 60007), 30), 60151: 100}


SPOTS = [(7, 4), (9, 5), (11, 8), (5, 7), (3, 5), (13, 3)]


@pytest.mark.parametrize("sizes", [(0, 0, 1), (0, 0, 1, 1), (1, 1), (1, 1, 1, 0, 0, 0), (0,) * 6])
def test_enemies_do_not_stand_on_each_other(sizes):
    ours = [(8, 10), (8, 7), (9, 9), (7, 8)]
    out = ground.spread(SPOTS[:len(sizes)], sizes, ours)
    cells = [c for at, size in zip(out, sizes) for c in ground.body(at, size)]
    assert len(set(cells)) == len(cells) and not set(cells) & {*ours, *ground.CAMP} and all(0 <= v < ground.SIDE for c in cells for v in c)
    assert out == SPOTS if not any(sizes) else out[sizes.index(1)] == (7, 4)              # 占 3×3 的站第一格


def test_route_team_order_only_changes_this_run():
    s, fights = state(), Fights()
    s.update(roles_owned=[1, 2, 3], role_uid_override={"1": "a", "2": "b", "3": "c"}, deploy=[1, 2], team_sub=[3])
    call(s, 0, (101, 101), fights)
    [reply] = call(s, 23, (2, 0, 1), fights)
    assert reply.s32 == ((532,), (2, 0, 1)) and s["dungeon_run"]["team"] == ["c", "a", "b"]
    [again] = call(s, 23, (1, 0), fights)                                                        # 下标是换过之后的
    assert again.s32[1] == (1, 0) and s["dungeon_run"]["team"] == ["a", "c"]
    for bad in ((0, 0), (0, 5), ()):
        [same] = call(s, 23, bad, fights)
        assert same.s32 == ((532,), (0, 1)) and s["dungeon_run"]["team"] == ["a", "c"]
    assert DG.team_uids({"team": list("abcde")}, []) == [list("abcd"), ["e"]]


def test_healing_between_battles_uses_what_the_last_battle_left(monkeypatch):
    from server.services import dungeon_heal as DH
    from server.services.battle import start as BS
    units = [{"uid": uid, "hp": hp, "ep": ep, "cp": 0, "attrs": {S_MAX_HP: 1000, S_MAX_EP: 100}, "skills": [160]} for uid, hp, ep in (("a", 300, 50), ("b", 950, 100), ("c", 1000, 100))]
    skill = {"_costDungeon": 20, "_expend": 2, "_costType": 0, "_element": 0, "cast": 0}
    for name in ("Crafts", "RoleData", "Heroes"):
        monkeypatch.setattr(DH, name, lambda design: None)
    monkeypatch.setattr(BS, "kits", lambda *a: [])
    monkeypatch.setattr(BS, "heroes", lambda *a: [dict(u) for u in units])
    monkeypatch.setattr(DH.K, "load", lambda design, sid: skill)
    monkeypatch.setattr(DH.effect, "healing", lambda me, ally, skill, rules: min(200, 1000 - ally["hp"]))
    team, left = [[(1, "a")], [(2, "b"), (3, "c")]], {"a": {"1": 300, "3": 50, "5": 9}}
    cast = lambda caster, targets, sid=160: DH.cast(None, {}, team, {}, left, sid, caster, targets)
    out, now = cast("a", ["a", "b", "c", "?"])
    assert out == [{"ep": 30, "hp": 500}, None, None, None, {"hp": 1000}]                       # 替补从第 5 个位置数
    assert now == {"a": {"1": 500, "3": 30, "5": 9}, "b": {"1": 1000}}
    assert cast("a", ["a"], 161) == ([], left) == cast("?", ["a"])
    skill["_costDungeon"] = 60
    assert cast("a", ["b"]) == ([], left)                                                        # EP 不够
    s, fights = state(), Fights()
    monkeypatch.setattr(N, "craft_data", lambda design, session: {})
    s.update(roles_owned=[1, 2, 3], role_uid_override={"1": "a", "2": "b", "3": "c"}, deploy=[1], team_sub=[2, 3])
    call(s, 0, (101, 101), fights)
    skill["_costDungeon"] = 20
    router = Router()
    N.register(router)
    ask = Rpc.make(S_DUNGEON, s32=[[16], [160]], strs=[['[["a"],["b"]]']])
    [reply] = router.dispatch(Ctx(FixedClock(NOW), s, design=D), ask)
    assert reply.s32 == ((272,), ()) and json.loads(reply.strs[0][0])[0] == {"ep": 30} and s[BS.CONDITION]["b"] == {"1": 1000}
    s["dungeon_run"] = None
    assert router.dispatch(Ctx(FixedClock(NOW), s, design=D), ask)[0].strs == (("[]",),)


def test_each_beaten_enemy_drops_one_item_of_the_group():
    rules = {"501": {"enemies": [[100108, 4]], "lv": 5, "drops": [30002, 30005]}}
    got = DB.drops({"group": 501, "roles": [100108] * 4}, rules, random.Random(3))
    assert sum(got.values()) == 4 and set(got) <= {30002, 30005}
    assert DB.drops({"group": 503, "roles": [100108]}, rules, random.Random(3)) == DB.drops({"group": 501, "roles": [1]}, RULES, random.Random(3)) == {}


def test_a_won_battle_puts_the_drops_in_the_bag_and_on_the_result_screen(monkeypatch):
    monkeypatch.setattr(DB, "rules", lambda path=None: {"501": {"enemies": [[100108, 3]], "lv": 5, "drops": [30002]}})
    s, reward = state(), {"items": {}, "sepiths": {}}
    call(s, 0, (101, 101))
    booked = {"source": "dungeon", "mob": 10100226, "group": 501, "roles": [100108] * 3}
    ctx = Ctx(FixedClock(NOW), s, design=D)
    N.battle_over(ctx, booked, {}, "lost", reward)
    assert reward["items"] == {}
    N.battle_over(ctx, booked, {}, "won", reward)
    ctx.commit()
    assert reward["items"] == {"30002": 3} and [(r["a"], r["bp"]) for r in s["items"].values()] == [(3, B.DUNGEON)] and s["dungeon_run"]["loot"]["items"] == {"30002": 3}


def test_failing_drops_keep_the_beaten_enemy_and_give_nothing(monkeypatch):
    monkeypatch.setattr(DB, "rules", lambda path=None: {"501": {"enemies": [[100108, 1]], "lv": 5, "drops": [30002]}})
    monkeypatch.setattr(DG, "add_loot", lambda work, given: 1 / 0)
    s, reward = state(), {"items": {}, "sepiths": {}}
    call(s, 0, (101, 101))
    ctx = Ctx(FixedClock(NOW), s, design=D)
    N.battle_over(ctx, {"source": "dungeon", "mob": 10100226, "group": 501, "roles": [100108]}, {}, "won", reward)
    ctx.commit()
    assert s[N.DONE] == {"20001_00000": ["10100226"]} and not s.get("items") and reward["items"] == {}


def test_a_run_whose_data_is_gone_is_given_up_on_reconnect():
    s = state()
    call(s, 0, (101, 101))
    s["dungeon_run"] = {**s["dungeon_run"], "section": 3604}
    [back] = call(s, 20, (0,))
    assert back.index == C_GENERAL and not s["dungeon_run"]


def test_anchors_can_be_left_empty(monkeypatch):
    monkeypatch.setattr(DL, "rules", lambda path=None: {**CHESTS, "anchors": {"101": {"count": 0}}})
    assert json.loads(call(state(), 0, (101, 101))[0].strs[0][0])["6"] == []
