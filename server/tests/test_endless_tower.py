"""无限之塔的同步、编成、开战、自动攻略、买钥匙、每月重置（services/endless_tower、modules/endless_tower）、打赢的收尾、每次通关奖励和战斗队伍
（legacy_bridge.install_endless_tower）、每日补满的钥匙（services/energy）、进度数据（services / modules progressive_data）。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_CURRENCY, C_ENDLESS_TOWER, C_ENERGY, C_PROGRESSIVE_DATA, C_QUEST, S_ENDLESS_TOWER, S_PROGRESSIVE_DATA   # noqa: E402
from server.modules import endless_tower as N                      # noqa: E402
from server.modules import progressive_data as PM                  # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import endless_tower as ET                    # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.services import progressive_data as PD                 # noqa: E402

JST = timezone(timedelta(hours=9))
MONDAY = datetime(2026, 12, 14, 12, 0, tzinfo=JST)                 # 业务日 12-14 周一


def cron(cid, action, group, energy=0, wday="", year="", month="", day="", hour="6", repeat=0, price=0):
    return cid, {"_id": cid, "_action": action, "_intargs": [group, 0, energy, price], "_wday": wday, "_year": year, "_month": month,
                 "_day": day, "_hour": hour, "_minute": "0", "_repeattimes": repeat, "_strargs": ["", "", "", ""]}


TABLES = {
    "cron": dict([cron(5001, 4, 0, 4096, year="2019", month="12", day="19", price=1), cron(5002, 5, 0, year="2030", month="12", day="31"),
                  cron(5003, 4, 1, 5001, year="2020", month="5", day="14"), cron(5004, 5, 1, year="2020", month="6", day="4"),
                  cron(5005, 4, 2, 5002, wday="1,2,5"), cron(5006, 5, 2, wday="2,3,6", hour="5"),
                  cron(5007, 4, 3, 5003, wday="1,3,6"), cron(5008, 5, 3, wday="2,4,7", hour="5")]),
    "energy": {t: {"_energyDefault": d, "_energyCapDefault": d, "_energyAutoFillType": ft, "_energyAutoFillParam": p, "_energyAutoFillAmount": a}
               for t, (d, ft, p, a) in {1: (40, 0, "360", 1), 16: (8, 0, "3600", 1), 17: (3, 0, "3600", 1), 256: (3, 0, "21600", 1),
                                        4096: (10, 0, "900", 1), 5002: (15, 1, "0,1,2,3,4,5,6", 15),
                                        5003: (15, 1, "0", 15)}.items()},
}


def tower(tid, group, sort, quest, trigger, cost=1, achvs=(0, 0, 0), wipe=0):
    return tid, {"_id": tid, "_group": group, "_sort": sort, "_quest": quest, "_trigger": trigger, "_costKey": cost,
                 "_stageAchvs": list(achvs), "_wipeOutGift": wipe}


TABLES.update({
    "endless_tower": dict([tower(1, 0, 1, 601, 2001, achvs=(71, 72, 0), wipe=901), tower(2, 0, 2, 602, 2002, cost=2),
                           tower(2001, 2, 1, 621, 2201), tower(3001, 3, 1, 631, 2301)]),
    "quest": {601: {"_id": 601, "_triggerOnReward": 801}, 602: {"_id": 602, "_triggerOnReward": 802}},
    "trigger": {2001: {"_aBattleMobGroup": 10001, "_aBattleScene": 208}, 2002: {"_aBattleMobGroup": 10002, "_aBattleScene": 209},
                2201: {"_aBattleMobGroup": 20001, "_aBattleScene": 208},
                801: {"_aGiftboxEnabled": True, "_aGiftboxId": 951}, 802: {"_aGiftboxEnabled": False, "_aGiftboxId": 952}},
    "mob_group": {10001: {"_mobClass": 0}},
    "role": {r: {"_spd": 10.0 + r % 10, "_hp": 300.0, "_commonAtk": 9000 + r % 10} for r in (800001, 800002)},
    "giftbox": {901: {"_typeData": [1], "_pidData": [16], "_amountData": [1100], "_id": 901},
                951: {"_typeData": [1], "_pidData": [16], "_amountData": [150], "_id": 951}},
    "itemdrop": {},
    "progressive_data": {1: {"_id": 1, "_sequence": "50,-1"}, 11: {"_id": 11, "_sequence": "15,20"}},
})
FLOORS = {"1": {"enemies": [[800002, 2], [800001, 1]], "lv": 3}, "2001": {"enemies": [[800001, 1]], "lv": 60}}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


D = Design()
MAIN = '[["role-local-1","role-local-2","role-local-3","role-local-4"],["role-local-5",null,null,null]]'
DEPLOY = [0, 2, 1, 2, 2, 2, 3, 2]
DEFAULT = ET.default_team(MAIN, DEPLOY)
OWNED = ["role-local-%d" % i for i in range(1, 6)]


class Legacy(dict):
    def __init__(self, battles=None):
        super().__init__(team=lambda: MAIN, deployment=lambda: DEPLOY, tower_challenged=lambda: None,
                         tower_battle=lambda *a: (battles if battles is not None else []).append(a))


def call(session, cmd, ints=(), strs=(), battles=None):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(MONDAY), session, design=D, legacy=Legacy(battles))
    return router.dispatch(ctx, Rpc.make(S_ENDLESS_TOWER, s32=[[cmd], list(ints)], strs=[list(strs)]))


def test_default_team_is_the_current_main_team_flattened():
    assert DEFAULT == (["role-local-1", "role-local-2", "role-local-3", "role-local-4", "role-local-5"], DEPLOY)
    assert ET.default_team('[["a",null,"b",null],["c",null,null,null]]', DEPLOY)[0] == ["a", "b"]     # 先发不满 4 人不带替补
    assert ET.default_team("坏", None) == ([], [])


def test_sync_gives_teams_only_for_groups_open_today():
    teams, remain, deploys = (json.loads(x) for x in ET.sync_strings(D, MONDAY.date(), {}, DEFAULT, OWNED))
    assert set(teams) == {"0", "2"} and teams["0"] == DEFAULT[0] and deploys["2"] == DEPLOY   # 周一（cron 星期 2）；限时塔（组 1）早关了
    assert remain == []
    saved = {"3": {"members": ["role-local-9"], "deploy": [1] * 8}}
    teams, _, deploys = (json.loads(x) for x in ET.sync_strings(D, MONDAY.date() + timedelta(days=1), saved, DEFAULT, OWNED + ["role-local-9"]))
    assert set(teams) == {"0", "3"} and teams["3"] == ["role-local-9"] and deploys["3"] == [1] * 8   # 周二：主塔和组 3


def test_sync_drops_roles_no_longer_owned():
    saved = {"0": {"members": ["role-local-9", "role-local-2"], "deploy": [1] * 8}, "2": {"members": ["role-local-9"], "deploy": [1] * 8}}
    teams, _, deploys = (json.loads(x) for x in ET.sync_strings(D, MONDAY.date(), saved, DEFAULT, OWNED))
    assert teams["0"] == ["role-local-2"] and deploys["0"] == [1] * 8
    assert teams["2"] == DEFAULT[0] and deploys["2"] == DEPLOY                # 一个都不剩：用当前那套编成


def test_save_team_checks_group_and_members():
    owned = ["role-local-1", "role-local-2", "role-local-7"]
    out, members, deploy = ET.save_team({}, D, 2, ["role-local-7", "role-local-1"], [3, 2, 1, 2, 2, 2, 0, 2], DEFAULT, owned)
    assert out == {"2": {"members": ["role-local-7", "role-local-1"], "deploy": [3, 2, 1, 2, 2, 2, 0, 2]}}
    assert ET.save_team(out, D, 2, ["role-local-2"], [], DEFAULT, owned)[2] == [3, 2, 1, 2, 2, 2, 0, 2]   # 只带塔组：站位沿用
    for group, members in ((9, ["role-local-1"]), (2, []), (2, ["role-local-1", "role-local-1"]), (2, ["role-local-99"]), (2, ["role-local-1"] * 9)):
        try:
            ET.save_team({}, D, group, members, DEPLOY, DEFAULT, owned)
        except ValueError:
            continue
        raise AssertionError((group, members))


def test_routes_sync_and_edit_team():
    s = {"roles_owned": [1, 2, 3, 4, 5]}
    [sync] = call(s, 2)
    assert sync.index == C_ENDLESS_TOWER and sync.s32 == ((4098,), (0, 1)) and set(json.loads(sync.strs[0][0])) == {"0", "2"}
    [edit] = call(s, 4, (2, 1, 2, 0, 2, 2, 2, 3, 2), ("role-local-3", "role-local-1"))
    assert edit.s32 == ((4100,), (0,)) and json.loads(edit.strs[0][0]) == ["role-local-3", "role-local-1"]
    assert s[ET.KEY]["2"]["deploy"] == [1, 2, 0, 2, 2, 2, 3, 2]
    [bad] = call(s, 4, (2,), ("role-local-999",))
    assert bad.s32 == ((4100,), (ET.INVALID_TOWER_ID,)) and s[ET.KEY]["2"]["members"] == ["role-local-3", "role-local-1"]
    assert json.loads(call(s, 2)[0].strs[0][0])["2"] == ["role-local-3", "role-local-1"]


def test_daily_fill_keys_top_up_once_per_business_day():
    rules = EN.Rules(D)
    assert 5002 in rules.types
    s, t = {}, MONDAY.timestamp()
    assert EN.get(s, rules, 5002, t) == 15
    EN.spend(s, rules, 5002, 12, t)
    assert EN.get(s, rules, 5002, t + 3600) == 3                          # 同一个业务日不补
    assert EN.get(s, rules, 5002, t + 86400) == 15                        # 第二天 06:00 以后补满
    EN.grant(s, rules, 5002, 10, t + 86400)
    assert EN.get(s, rules, 5002, t + 2 * 86400) == 25                   # 买来的超过补满量不往下压


def test_daily_fill_only_on_listed_weekdays():
    rules = EN.Rules(D)
    s, t = {}, MONDAY.timestamp()
    EN.spend(s, rules, 5003, 12, t)
    assert EN.get(s, rules, 5003, t + 86400) == 3                         # 周二不在补满日里
    assert EN.get(s, rules, 5003, t + 6 * 86400) == 15                    # 周日补满


def done(*quests):
    return {str(q): {"id": q, "status": 4} for q in quests}


def test_start_checks_open_group_previous_floor_and_keys():
    rules, t = EN.Rules(D), MONDAY.timestamp()
    s = {}
    row, updates = ET.start(D, s, rules, 1, MONDAY.date(), t)
    assert row["_id"] == 1 and s["energies"]["4096"] == 9 and json.loads(updates[0])["energy"] == 9
    for tid, state in ((2, {}), (3001, {}), (77, {})):                       # 上一层没打过、塔组今天没开（组 3 周一关）、层不存在
        try:
            ET.start(D, state, rules, tid, MONDAY.date(), t)
        except ET.Refused as e:
            assert e.code == ET.INVALID_TOWER_ID
            continue
        raise AssertionError(tid)
    s = {"quests": done(601), "energies": {"4096": 1}}
    try:
        ET.start(D, s, rules, 2, MONDAY.date(), t)                           # 第 2 层要 2 把
        raise AssertionError("钥匙不够也开了")
    except ET.Refused as e:
        assert e.code == ET.KEY_NOT_ENOUGH
    s = {}
    ET.start(D, s, rules, 2001, MONDAY.date(), t)
    assert s["energies"]["5002"] == 14 and "4096" not in s["energies"]       # 属性塔扣自己塔组的钥匙
    s = {"in_battle": True}
    try:
        ET.start(D, s, rules, 1, MONDAY.date(), t)                           # 正在打（重发、连点）：不再扣
        raise AssertionError("战斗中又开了一场")
    except ET.Refused as e:
        assert e.code == ET.INVALID_TOWER_ID and "energies" not in s


def test_battle_spec_reads_the_lineup_file_and_the_trigger():
    spec = ET.battle_spec(D, D.row("endless_tower", 1), FLOORS)
    assert spec["roles"] == [800002, 800002, 800001] and spec["lv"] == 3 and spec["group"] == 10001 and spec["scene"] == 208
    assert spec["trigger_id"] == 2001 and spec["enemy_craft_rate"] == ET.CRAFT_RATE and (spec["ai_skill"], spec["source"]) == (100, "tower") and spec["atk_list"] == [9002, 9002, 9001]
    assert len(set(spec["uids"])) == 3
    assert ET.battle_spec(D, D.row("endless_tower", 2), FLOORS) is None     # 编成文件里没有这一层


def test_the_floor_rules_follow_the_floor_and_who_is_there(monkeypatch, tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"effects": [{"floors": [[1, 3], 9], "side": "player", "notes": ["a", "b"]},
                                            {"floors": [2], "side": "enemy", "with": "水着・ティータ", "notes": ["c"]}]}), encoding="utf-8")
    names = {1: "ティータ・ラッセル", 2: "水着‧ティータ", 3: None}
    monkeypatch.setattr(ET, "role_name", lambda design, rid: names[rid])
    everyone = [("player", "a", []), ("player", "b", [])]
    assert ET.notes(D, 2, [1, 2, 3], str(path)) == [*everyone, ("enemy", "c", [1])]
    assert ET.notes(D, 2, [1, 3], str(path)) == ET.notes(D, 9, [2], str(path)) == everyone and ET.notes(D, 4, [2], str(path)) == []


def test_party_is_the_tower_team_split_into_starters_and_bench():
    saved = {"2": {"members": ["role-local-%d" % i for i in (5, 1, 2, 3, 4)], "deploy": [1] * 8}}
    rid_of = {"role-local-%d" % i: i for i in range(1, 6)}
    assert ET.party(saved, 2, DEFAULT, OWNED, rid_of) == {"starters": [5, 1, 2, 3], "subs": [4], "slots": [1] * 8}
    assert ET.party({}, 0, DEFAULT, OWNED, rid_of)["starters"] == [1, 2, 3, 4]      # 没存过：当前那套编成


def test_route_start_stage_spends_the_key_replies_then_starts_the_battle(monkeypatch):
    monkeypatch.setattr(ET, "lineups", lambda path=None: FLOORS)
    s, battles = {"roles_owned": [1, 2, 3, 4, 5]}, []
    energy, reply = call(s, 1, (1, 0), battles=battles)
    assert energy.index == C_ENERGY and json.loads(energy.strs[0][0])["energy"] == 9
    assert reply.index == C_ENDLESS_TOWER and reply.s32 == ((4097,), (0, 1, 0))
    [(tid, quest, team, spec)] = battles
    assert (tid, quest, team["starters"], team["subs"], spec["roles"]) == (1, 601, [1, 2, 3, 4], [5], [800002, 800002, 800001])
    [locked] = call(s, 1, (2, 0), battles=battles)
    assert locked.s32 == ((4097,), (ET.INVALID_TOWER_ID, 2, 0)) and len(battles) == 1
    s2 = {"quests": done(601), "energies": {"4096": 0}}
    [short] = call(s2, 1, (2, 0), battles=battles)
    assert short.s32 == ((4097,), (ET.KEY_NOT_ENOUGH, 2, 0)) and s2["energies"]["4096"] == 0


def test_wipe_out_needs_all_stars_and_gives_the_wipe_gift():
    s = {"quests": done(601), "achievements": {"71": 1}}
    [bad] = call(s, 1, (1, 1))
    assert bad.s32 == ((4097,), (ET.ACHV_NOT_ENOUGH, 1, 1)) and "energies" not in s
    s["achievements"]["72"] = 1
    *pushes, reply = call(s, 1, (1, 1))
    assert reply.s32 == ((4097,), (0, 1, 1)) and json.loads(reply.strs[0][0]) == {"currency": {"16": 1100}, "item": {}, "role": {}}
    assert s["energies"]["4096"] == 9 and C_ENERGY in [p.index for p in pushes]
    s["quests"].update(done(602))
    [nogift] = call(s, 1, (2, 1))
    assert nogift.s32 == ((4097,), (ET.CAN_NOT_WIPE_OUT, 2, 1))
    TABLES["endless_tower"][2]["_wipeOutGift"] = 901                         # 有礼盒但没有评价星：也不能自动攻略（all([]) 不算拿齐）
    try:
        [nostar] = call(s, 1, (2, 1))
        assert nostar.s32 == ((4097,), (ET.CAN_NOT_WIPE_OUT, 2, 1))
    finally:
        TABLES["endless_tower"][2]["_wipeOutGift"] = 0


def fake_legacy(monkeypatch):
    import types
    log = {"quests": [], "gifts": [], "stars": [], "runs": [], "persist": 0}
    done_ = set()

    def complete(conn, q, run_reward=True):
        assert run_reward is False
        done_.add(q)
        log["quests"].append(("complete", q))
    monkeypatch.setitem(sys.modules, "quests", types.SimpleNamespace(
        done=lambda conn, q: q in done_, start=lambda conn, q: log["quests"].append(("start", q)), complete=complete,
        persist=lambda conn: log.__setitem__("persist", log["persist"] + 1)))
    monkeypatch.setitem(sys.modules, "rewards", types.SimpleNamespace(grant_result=lambda conn, res, tag="": log["gifts"].append(res["currency"])))
    monkeypatch.setitem(sys.modules, "achv", types.SimpleNamespace(grant=lambda conn, ids: log["stars"].append(list(ids))))
    monkeypatch.setitem(sys.modules, "endless_tower", types.SimpleNamespace(is_tower_trigger=None, after_battle=None))
    log["exp"] = []

    def reward_json(conn, win):                                               # 旧结算：一场只算一次
        if not win:
            return {"items": {}}
        if conn.state.get("battle_rewarded"):
            return conn.state["battle_reward_json"]
        out = {"items": {"5": 1}, "sepiths": {}, "exps": {}, "death": 0}
        conn.state.update(battle_rewarded=True, battle_reward_json=out)
        return out
    monkeypatch.setitem(sys.modules, "battle", types.SimpleNamespace(
        player_starter_roles=lambda conn=None: ["main"], bench_roles=lambda conn=None: ["sub"],
        _ally_battle_slots=lambda conn: conn.state.get("deploy_slots"), run_auto_battle=lambda conn, mobs=None: log["runs"].append(mobs),
        push_start_battle=lambda conn: log["runs"].append("开场"), reward_json=reward_json))
    monkeypatch.setitem(sys.modules, "leveling", types.SimpleNamespace(
        add_xp=lambda conn, n: log["exp"].append(n), push_update=lambda conn: log["exp"].append("推送")))
    return log


class Conn:
    def __init__(self, state):
        self.state = state


def test_bridge_settles_only_the_floor_being_fought_and_gives_the_first_clear_gift_once(monkeypatch):
    from server import legacy_bridge as LB
    log = fake_legacy(monkeypatch)
    LB.install_endless_tower(D)
    import endless_tower as LT
    assert LT.is_tower_trigger(2201) and not LT.is_tower_trigger(200001)     # 认的是表里的触发器，不是 PC 版的号段
    conn = Conn({})
    LT.after_battle(conn, 2001)
    assert log["quests"] == [] and log["stars"] == []                          # 没在打这一层：不结算
    conn.state[LB.TOWER_BATTLE] = {"tower": 1}
    LT.after_battle(conn, 2001)
    assert log["quests"] == [("start", 601), ("complete", 601)] and log["gifts"] == [{16: 150}] and log["stars"] == [[71, 72]]
    assert LB.TOWER_BATTLE not in conn.state and log["persist"] == 1
    conn.state[LB.TOWER_BATTLE] = {"tower": 1}
    LT.after_battle(conn, 2001)                                                # 再打一次：任务已完成，不再发初回奖励；星照给
    assert len(log["quests"]) == 2 and len(log["gifts"]) == 1 and len(log["stars"]) == 2


def test_bridge_battle_uses_the_tower_party_until_another_battle_starts(monkeypatch):
    from server import legacy_bridge as LB
    log = fake_legacy(monkeypatch)
    LB.install_endless_tower(D)
    import battle as B
    conn = Conn({"deploy_slots": [0] * 8})
    party = {"starters": [5, 1], "subs": [2], "slots": [3, 2, 1, 2, 2, 2, 0, 2]}
    conn.state.update({LB.TOWER_PARTY: party, LB.TOWER_ARMED: True})
    B.run_auto_battle(conn, "塔")
    assert B.player_starter_roles(conn) == [5, 1] and B.bench_roles(conn) == [2] and B._ally_battle_slots(conn) == party["slots"]
    assert LB.TOWER_ARMED not in conn.state                                   # 标记用掉了，队伍留到结算之后
    B.run_auto_battle(conn, "别的战斗")
    assert LB.TOWER_PARTY not in conn.state and B.player_starter_roles(conn) == ["main"] and B._ally_battle_slots(conn) == [0] * 8
    assert log["runs"] == ["塔", "别的战斗"]
    conn.state.update({LB.TOWER_PARTY: party, "battle_mobs": {"trigger_id": 2001}})
    B.push_start_battle(conn)
    assert conn.state[LB.TOWER_PARTY] == party                                # 塔自己的开场：留着
    conn.state["battle_mobs"] = {"trigger_id": 151}
    B.push_start_battle(conn)                                                 # 不走 run_auto_battle 的别的战斗（任务 151）开场：清掉
    assert LB.TOWER_PARTY not in conn.state and log["runs"][-2:] == ["开场", "开场"]


def test_progressive_price_follows_the_client_sequence_rules():
    assert [PD.price(D, 1, n) for n in range(3)] == [50, 50, 50]                # 末尾 -1：之后一直用最后一个价格
    assert [PD.price(D, 11, n) for n in range(3)] == [15, 20, -1]               # 没有 -1：用完就买不了
    assert PD.price(D, 0, 0) == -1 and PD.price(D, 99, 0) == -1
    s = {}
    PD.bump(s, 1, 1000)
    PD.bump(s, 1, 2000)
    assert PD.count(s, 1) == 2 and json.loads(PD.entry_json(s, 1)) == {"id": 1, "count": 2, "last_update": 2000}
    assert json.loads(PD.entry_json(s, 11)) == {"id": 11, "count": 0, "last_update": 0}
    assert json.loads(PD.sync_json(s)) == {"1": {"id": 1, "count": 2, "last_update": 2000}}


def test_progressive_routes():
    router = Router()
    PM.register(router)
    s = {PD.KEY: {"1": {"count": 3, "last_update": 7}}}
    [sync] = router.dispatch(Ctx(FixedClock(MONDAY), s, design=D), Rpc.make(S_PROGRESSIVE_DATA, u32=[[1], []]))
    assert sync.index == C_PROGRESSIVE_DATA and sync.u32 == ((99,), ()) and json.loads(sync.strs[0][0])["1"]["count"] == 3
    [upd] = router.dispatch(Ctx(FixedClock(MONDAY), s, design=D), Rpc.make(S_PROGRESSIVE_DATA, u32=[[2], [1]]))
    assert upd.u32 == ((98,), ()) and json.loads(upd.strs[0][0]) == {"id": 1, "count": 3, "last_update": 7}


def test_buy_key_tops_up_the_floor_cost_with_bc():
    rules, t = EN.Rules(D), MONDAY.timestamp()
    s = {"quests": done(601), "energies": {"4096": 0}, "currencies": {"1": [120, 0]}}
    out = ET.buy_key(D, s, rules, 2, MONDAY.date(), t)                       # 第 2 层要 2 把，一把 50
    assert (out["keys"], out["price"]) == (2, 100) and s["energies"]["4096"] == 2 and s["currencies"]["1"] == [20, 0]
    assert PD.count(s, 1) == 1 and out["updates"] and out["energy_updates"]
    assert ET.buy_key(D, s, rules, 2, MONDAY.date(), t)["keys"] == 0 and s["currencies"]["1"] == [20, 0]   # 已经够了：不收钱
    s["energies"]["4096"] = 0
    attr = {"currencies": {"1": [999, 0]}}
    EN.spend(attr, rules, 5002, 15, t)                                       # 今天的补满已经用完
    for state, tower, code in ((s, 2, ET.CAN_NOT_WITHDRAW),                                     # BC 不够
                               (attr, 2001, ET.ILLEGAL_BUY_PRICE),                              # 属性塔不能买
                               ({}, 2, ET.INVALID_TOWER_ID)):                                    # 上一层没打过
        try:
            ET.buy_key(D, state, rules, tower, MONDAY.date(), t)
        except ET.Refused as e:
            assert e.code == code
            continue
        raise AssertionError(tower)


def test_route_buy_key_replies_with_tower_and_wipe_flag():
    s = {"quests": done(601), "energies": {"4096": 1}, "currencies": {"1": [500, 0]}}
    *pushes, reply = call(s, 3, (2, 1, 1))
    assert reply.s32 == ((4099,), (0, 2, 1)) and {C_CURRENCY, C_ENERGY} <= {p.index for p in pushes}
    assert s["energies"]["4096"] == 2 and s["currencies"]["1"] == [450, 0]
    s2 = {"quests": done(601), "energies": {"4096": 0}, "currencies": {"1": [10, 0]}}
    [poor] = call(s2, 3, (2, 2, 0))
    assert poor.s32 == ((4099,), (ET.CAN_NOT_WITHDRAW, 2, 0)) and s2["currencies"]["1"] == [10, 0] and PD.KEY not in s2


def test_month_reset_clears_floor_quests_but_keeps_stars():
    s = {"quests": {**done(601, 602), "9": {"id": 9, "status": 4}}, "achievements": {"71": 1}}
    assert ET.month_reset(D, s, "2026-12-31", "2026-12-30") == []
    assert ET.month_reset(D, s, "2027-01-01", None) == []                    # 第一次登录不删
    assert ET.month_reset(D, s, "2027-01-01", "2026-12-31") == [601, 602]
    assert set(s["quests"]) == {"9"} and s["achievements"] == {"71": 1}


def test_new_day_across_a_month_pushes_quest_resets():
    s = {"quests": done(601)}
    ctx = Ctx(FixedClock(MONDAY), s, design=D)
    N.new_day(ctx, day="2027-01-01", previous="2026-12-31")
    [reset] = ctx.out
    assert reset.index == C_QUEST and reset.u32 == ((517,), (601,))
    ctx.commit()
    assert s["quests"] == {}


def test_clear_reward_parts():
    row = dict(D.row("endless_tower", 1), _rExp="50")
    from server.services.rewards import Rewards
    assert ET.clear_gift(Rewards(TABLES["giftbox"], {}), row) == {"currency": {16: 1100}, "items": {}}
    assert ET.clear_gift(Rewards(TABLES["giftbox"], {}), D.row("endless_tower", 2)) == {"currency": {}, "items": {}}
    assert ET.clear_exp(row) == 50 and ET.clear_exp(D.row("endless_tower", 2001)) == 0
    assert ET.counts_daily(row) and not ET.counts_daily(D.row("endless_tower", 2001))

    class Achv:
        def table(self, name):
            return {4102: {"_achvParent": 471}, 4101: {"_achvParent": 471}, 9: {"_achvParent": 1}}
    assert [ET.clear_achievement(Achv(), {"_group": g, "_sort": n}) for g, n in ((0, 10), (0, 20), (0, 30), (0, 5), (2, 10))] == [4101, 4102, 0, 0, 0]


def test_route_start_counts_the_daily_challenge_only_for_the_main_tower(monkeypatch):
    monkeypatch.setattr(ET, "lineups", lambda path=None: FLOORS)
    counted = []
    s = {"roles_owned": [1, 2, 3, 4, 5]}
    router = Router()
    N.register(router)
    legacy = Legacy([])
    legacy["tower_challenged"] = lambda: counted.append(1)
    for tower in (1, 2001):
        ctx = Ctx(FixedClock(MONDAY), s, design=D, legacy=legacy)
        router.dispatch(ctx, Rpc.make(S_ENDLESS_TOWER, s32=[[1], [tower, 0]], strs=[[]]))
        ctx.commit()
    assert counted == [1]                                                    # 属性塔不算


def test_bridge_gives_the_clear_reward_once_and_lists_the_drops(monkeypatch):
    from server import legacy_bridge as LB
    log = fake_legacy(monkeypatch)
    TABLES["endless_tower"][1]["_rExp"] = "50"
    TABLES["giftbox"][901] = {"_typeData": [1, 2], "_pidData": [16, 300011], "_amountData": [1100, 1], "_id": 901}
    try:
        LB.install_endless_tower(D)
        import battle as B
        conn = Conn({"battle_mobs": {"trigger_id": 2001}})
        assert B.reward_json(conn, True)["items"] == {"5": 1} and log["gifts"] == [] and log["exp"] == []   # 没在打塔
        conn = Conn({"battle_mobs": {"trigger_id": 2001}, LB.TOWER_BATTLE: {"tower": 1}})
        out = B.reward_json(conn, True)
        assert out["items"] == {"5": 1, "300011": 1} and log["gifts"] == [{16: 1100}] and log["exp"] == [50] and conn.state["player_level_push_pending"]
        assert B.reward_json(conn, True) is out and len(log["gifts"]) == 1      # 同一场再取：不再发
        assert B.reward_json(Conn({"battle_mobs": {"trigger_id": 2001}, LB.TOWER_BATTLE: {"tower": 1}}), False) == {"items": {}}
    finally:
        TABLES["endless_tower"][1].pop("_rExp")
        TABLES["giftbox"][901] = {"_typeData": [1], "_pidData": [16], "_amountData": [1100], "_id": 901}
