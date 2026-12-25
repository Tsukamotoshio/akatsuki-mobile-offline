"""成就（services/achievement 和 modules/achievement）：同步分包、轮询、领奖（放不下不领）、一键领取、安全校验。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_ACHIEVEMENT, C_BACKPACK, C_CURRENCY, C_ROLE, S_ACHIEVEMENT  # noqa: E402
from server.modules import achievement as N                        # noqa: E402
from server.modules import role as R                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import achievement as A                       # noqa: E402
from server.services import bag as B                               # noqa: E402
from server.tests.test_role_training import Design as Base, Legacy, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
POTION = 700
TABLES["item"][POTION] = {"_class": 2, "_setting": 14, "_storage_stack": 99}
TABLES["role"][66] = role(66, 66)


def row(i, kind=0, rid=0, amount=0, point=0, note=0):
    return {"_id": i, "_rewardType": kind, "_rewardID": rid, "_rewardAmount": amount, "_rewardPoint": point, "_achvNotification": note, "_achvType": 7, "_checkCount": 0}


TABLES["achievement"] = {r["_id"]: r for r in (row(1, 1, 16, 500, 10), row(2, 2, POTION, 3, 5), row(3, 3, 66, 2, 0), row(4), row(5, 7, 9, 1), row(6, 6, 1, 9),
                                               row(7, 5, 1, 3000), row(8, 1, 16, 1), row(9, 1, 16, 1), row(10, 7, 777, 1), row(11, 7, 778, 1),
                                               dict(row(12, 1, 16, 7), _achvType=6))}
TABLES["giftbox"] = {777: {"_id": 777, "_typeData": [1, 2], "_pidData": [16, POTION], "_amountData": [40, 2]}, 778: {"_id": 778, "_typeData": [0], "_pidData": [0], "_amountData": [0]}}
TABLES["itemdrop"] = {}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


D = Design()


def setup(done=(1, 2, 3, 4, 5, 6, 7), **extra):
    s = state(roles_owned=[201], achievements={str(i): 100 + i for i in done}, items={}, item_slot_next=1, currencies={"16": [0, 0]})
    s.update(extra)
    return s


def test_rewards_points_and_unclaimed_come_from_the_mobile_table():
    assert A.reward_of(D, 1) == (1, 16, 500) and A.reward_of(D, 4) is None
    assert A.reward_of(D, 5) is None and A.reward_of(D, 99) is None                                 # 7 型指向不存在的礼盒
    assert A.reward_of(D, 10) == (7, 777, 1) and A.reward_of(D, 11) is None                         # 有内容的礼盒按礼盒发，空礼盒没有奖励
    assert A.manual_ids(D) == {12}
    s = setup()
    assert A.total_point(D, s) == 15 and A.unclaimed(D, s) == [1, 2, 3, 6, 7]


def test_claim_pays_currency_item_role_and_asks_the_legacy_side_for_level_and_energy():
    s = setup()
    assert A.claim(D, s, 1)["updates"] and s["currencies"]["16"] == [500, 0]
    assert A.claim(D, s, 2)["changes"] and sum(r["a"] for r in s["items"].values()) == 3
    r = A.claim(D, s, 3)
    assert r["new_roles"] == [66] and r["gave_roles"] and s["role_dupes"] == {"66": ["role-local-66#1"]}
    assert A.claim(D, s, 7)["level"] == 3000 and A.claim(D, s, 6)["energy"] == (1, 9)
    assert sorted(s["achv_rewarded"]) == [1, 2, 3, 6, 7] and A.unclaimed(D, s) == []
    g = setup(done=(10,))
    r = A.claim(D, g, 10)
    assert g["currencies"]["16"] == [40, 0] and r["changes"] and g["achv_rewarded"] == [10]                   # 7 型：按礼盒发


def test_claim_refusals_change_nothing():
    base = setup(done=(1, 3, 4, 5), roles_owned=list(range(1, 50)) + [201])
    for aid in (2, 4, 5, 99, 8):                                     # 没达成、没奖励、7 型没有奖励、不存在
        s = copy.deepcopy(base)
        with pytest.raises(A.Refused):
            A.claim(D, s, aid)
        assert s == base
    with pytest.raises(A.Refused):
        A.claim(D, copy.deepcopy(base), 3)                           # 角色栏放不下 2 个（只剩 1 格）
    s = copy.deepcopy(base)
    A.claim(D, s, 1)
    with pytest.raises(A.Already):
        A.claim(D, s, 1)                                             # 已经领过（回成功让客户端刷新，不是错误）
    full = setup(done=(2,), items={str(i): {"a": 1, "slot": i, "bp": 3} for i in range(1, 151)}, item_slot_next=151)
    with pytest.raises(A.Refused):
        A.claim(D, full, 2)                                          # 倉庫满了


def test_claim_all_skips_manual_ids_and_the_ones_that_do_not_fit():
    s = setup(roles_owned=list(range(1, 50)) + [201])
    done, results, failed = A.claim_all(D, s, skip={2})
    assert done == [1, 6, 7] and len(results) == 3 and failed        # 2 手动；3 角色栏放不下（要提示）
    ok = setup(done=(1, 2))
    assert A.claim_all(D, ok, skip={2})[2] is False                  # 只有手动的被跳过：不算失败


def test_init_packets_split_set_flags_and_drop_ids_the_mobile_table_does_not_have():
    s = setup(done=(1, 2, 3, 4, 5, 6, 7, 123456))
    first, second = A.init_packets(D, s, {8: (1, 10), 9: (0, 10)})                       # achieved 一包、percentage 一包（第一包带 point / reward）
    assert first["flag"] == A.HAS_POINT | A.HAS_ACHIEVED | A.HAS_REWARD | A.MORE and first["point"] == 15
    assert [a["id"] for a in first["achieved"]] == [1, 2, 3, 4, 5, 6, 7] and first["reward"] == [1, 2, 3, 6, 7]
    assert second["flag"] == A.HAS_PERCENTAGE and {"id": 8, "per": 10} in second["percentage"] and not any(p["id"] == 9 for p in second["percentage"])
    big = setup(done=range(1, 9))
    old, A.PACKET_BYTES = A.PACKET_BYTES, 40
    try:
        packets = A.init_packets(D, big, {})
    finally:
        A.PACKET_BYTES = old
    assert len(packets) > 2 and all(p["flag"] & A.MORE for p in packets[:-1]) and not packets[-1]["flag"] & A.MORE and packets[0]["flag"] & A.HAS_POINT


def test_poll_returns_the_queue_once():
    s = {"achv_pending": [{"t": 1, "id": 4, "v1": 7}, {"t": 2, "id": 4, "v1": 0, "v2": 5}]}
    assert json.loads(A.poll(s)) == [{"type": 1, "data": {"id": 4, "v1": 7, "v2": 0}}, {"type": 2, "data": {"id": 4, "v1": 0, "v2": 5}}]
    assert A.poll(s) is None and s["achv_pending"] == []


class AchLegacy(Legacy):
    def __init__(self):
        super().__init__()
        self.claimed = []

    def providers(self):
        return dict(super().providers(), achv_progress=lambda: {}, achv_manual=lambda: {2}, achv_claimed=self.claimed.append)


def call(session, cmd, ints=(), legacy=None):
    router = Router()
    N.register(router)
    providers = (legacy or AchLegacy()).providers()
    providers.update(roles_teams=lambda saved: R.load_teams(saved, R.EMPTY_TEAM, R.DEFAULT_DEPLOY),
                     roles_sync=lambda teams: R.sync_messages(Design(), session, providers, teams)[1])
    ctx = Ctx(None, session, design=Design(), legacy=providers)
    return router.dispatch(ctx, Rpc.make(S_ACHIEVEMENT, u32=[[cmd], list(ints)], u64=[[88]]))


def test_routes_echo_the_id_and_reply_in_the_client_shapes():
    s = setup()
    out = call(s, N.INIT)
    assert out[0].u32 == ((33,), (0,)) and out[0].u64 == ((88,),) and json.loads(out[0].strs[0][0])["point"] == 15
    assert call(s, N.POLL)[0].u32 == ((35,), (0,))
    s["achv_pending"] = [{"t": 1, "id": 1, "v1": 1}]
    assert call(s, N.POLL)[0].u32 == ((34,), (0,)) and s["achv_pending"] == []
    out = call(s, N.REWARD, [1])
    assert cmds(out) == [(C_CURRENCY, 513), (C_ACHIEVEMENT, 36)] and out[-1].u32 == ((36,), (0,)) and out[-1].strs == (("1",),)
    before = copy.deepcopy(s)
    assert call(s, N.REWARD, [1])[0].u32 == ((36,), (0,)) and call(s, N.REWARD, [99])[0].u32 == ((36,), (3,)) and s == before   # 已领过：成功；没达成：错误
    legacy = AchLegacy()
    out = call(s, N.REWARD_ALL, legacy=legacy)
    order = cmds(out)
    assert order.index((C_ROLE, 513)) < order.index((C_ACHIEVEMENT, 37)) and (C_BACKPACK, 145) not in order            # 2 是手动的
    assert json.loads(out[-1].strs[0][0]) == {"all_success": 1, "list": [3, 6, 7]} and len(legacy.claimed) == 1
    assert call(s, N.EXCHANGE)[0].u32 == ((38,), (0,)) and call(s, N.SHARING)[0].u32 == ((39,), (0,))


def test_a_full_roster_makes_reward_all_say_not_everything_succeeded():
    s = setup(roles_owned=list(range(1, 50)) + [201])
    out = call(s, N.REWARD_ALL)
    assert json.loads(out[-1].strs[0][0]) == {"all_success": 0, "list": [1, 6, 7]}


def test_init_and_poll_failures_reply_with_the_error_codes():
    s = setup(achievements={"1": "oops"})
    out = call(s, N.INIT)
    assert out[0].u32 == ((33,), (1,))
    s["achv_pending"] = [{"t": 1}]
    assert call(s, N.POLL)[0].u32 == ((34,), (2,))


def test_reward_all_sends_one_merged_backpack_change():
    s = setup(done=(2, 10))
    out = call(s, N.REWARD_ALL)
    assert [c for c in cmds(out) if c[1] == 145] == [(C_BACKPACK, 145)]


def test_the_bridge_turns_the_mobile_table_into_the_metadata_the_legacy_counting_reads(monkeypatch):
    import types
    from server import legacy_bridge as LBR
    fake = types.ModuleType("achv")
    fake.WEEKLY_ALL_IDS = frozenset({9210})
    fake.DAILY_ALL_IDS = frozenset({9122, 9158, 9999})                      # 旧实现（PC 版）的日間 id
    fake.progress_map = lambda conn: {9122: (3, 10), 9999: (1, 1), 2: (1, 2)}
    fake._daily = lambda conn: {"counts": {"d_tower": 6}}
    fake._period = lambda conn, kind: {}
    dropped, listed = [], {5209710}
    fake._remove_reward_notification = lambda conn, aid: dropped.append(aid)
    monkeypatch.setitem(sys.modules, "notifications", types.SimpleNamespace(
        has=lambda conn, nid: nid in listed, add=lambda conn, nid: listed.add(nid), remove=lambda conn, nid: listed.discard(nid)))
    monkeypatch.setitem(sys.modules, "achv", fake)
    monkeypatch.setitem(TABLES["achievement"], 9710, row(9710, 1, 16, 5, note=5209710))
    monkeypatch.setitem(TABLES["achievement"], 9811, row(9811, 1, 16, 5, note=5209710))
    TABLES["achievement"][9122] = dict(row(9122), _achvParent=911, _checkCount=5)
    monkeypatch.setitem(TABLES, "beginner_carnival", {})
    conn = types.SimpleNamespace(state={})
    try:
        LBR.install_achievement(D)
        assert fake.DAILY_ALL_IDS == {9122}
        assert fake.progress_map(conn) == {2: (1, 2), 9122: (6, 5)}      # 旧的日間进度换成手游表的
        daily = []
        fake.on_daily = lambda conn, key, n=1: daily.append((key, n))
        fake.on_train(conn)                                                 # 角色训练和熟練度訓練分开记
        fake.on_proficiency(conn, 3)
        assert conn.state == {"char_train_count": 1, "train_count": 3} and daily == [("d_char", 1), ("d_prof", 3)]
        monkeypatch.setitem(TABLES, "beginner_carnival", {1: {}})           # フェスティバル算不出来，别的照算
        assert fake.progress_map(conn)[2] == (1, 2)
        conn.state = {"achievements": {"9710": 1, "9811": 1}, "achv_rewarded": [9710]}
        fake._remove_reward_notification(conn, 9710)                        # 9811 共用这条通知，还没领
        assert dropped == [] and fake.ensure_reward_notifications(conn) == 0 and listed == {5209710}
        listed.clear()
        assert fake.ensure_reward_notifications(conn) == 1 and listed == {5209710}
        conn.state["achv_rewarded"].append(9811)
        fake._remove_reward_notification(conn, 9811)
        assert dropped == [9811] and fake.ensure_reward_notifications(conn) == 0 and not listed
    finally:
        del TABLES["achievement"][9122]
    meta = fake._load_meta()
    assert meta["rewards"]["1"] == [1, 16, 500] and meta["points"] == {"1": 10, "2": 5} and "5" not in meta["rewards"] and meta["rewards"]["10"] == [7, 777, 1]
    assert set(meta["rewarded_ids"]) == {1, 2, 3, 6, 7, 8, 9, 10, 12, 9710, 9811}


def test_other_progress_takes_the_mobile_needs():
    rows = {9210: {"_achvExpire": 2, "_checkCount": 30}, 9322: {"_achvExpire": 3, "_checkCount": 40}, 3443: {"_achvExpire": 0, "_checkCount": 1000},
            9508: {"_achvExpire": 0, "_checkCount": 1800}, 9536: {"_achvExpire": 0, "_checkCount": 6000}}
    table = type("Table", (), {"table": lambda self, name: rows})()
    prog = {9210: (3, 100), 9322: (1, 40), 3443: (2, 50), 9508: (1, 1), 9536: (900, 3200), 4006: (6, 6)}
    assert A.on_mobile(table, prog) == {9210: (3, 30), 9322: (1, 50), 3443: (2, 50), 9508: (900, 1800), 9536: (900, 6000)}


def test_daily_progress_uses_the_mobile_ids_and_check_counts():
    class Daily:
        def table(self, name):
            rows = {9110: (911, 1), 9122: (911, 5), 9123: (911, 2), 9140: (913, 10), 9141: (913, 1), 9158: (915, 15), 9160: (915, 3), 9155: (915, 3)}
            return {i: {"_achvParent": p, "_checkCount": c} for i, (p, c) in rows.items()} if name == "achievement" else {}
    d = Daily()
    assert A.daily_ids(d) == {9110, 9122, 9123, 9140, 9141, 9158, 9160, 9155}
    prog = A.daily_progress(d, {"d_tower": 10, "d_explore": 1})
    assert prog[9122] == (10, 5) and prog[9140] == (10, 10) and prog[9158] == (10, 15)       # 手游这三个是「無限の塔を○回挑戦」
    assert prog[9123] == (2, 2) and prog[9141] == (1, 1) and prog[9160] == (3, 3)            # 总数成就：本组完成了几个（不算自己）
    assert prog[9155] == (0, 3) and 9111 not in prog                                        # 表里没有的不列
    assert A.daily_progress(d, {"d_raid_damage": 5})[9155] == (5, 3)
    assert A.weekly_raid_progress(d, {"w_raid": 1}) == {}


def test_daily_need_follows_the_text_where_the_table_disagrees():
    class Daily:
        def table(self, name):
            return {9111: {"_achvParent": 911, "_checkCount": 1}} if name == "achievement" else {}
    assert A.daily_progress(Daily(), {"d_battle": 1})[9111] == (1, 3)


def test_challenge_and_event_items_count_what_was_done_over_time():
    def step(parent, need):
        return {"_achvParent": parent, "_checkCount": need}

    class Steps:
        def table(self, name):
            return {9710: step(971, 1), 9711: step(971, 90), 9811: step(981, 1), 9812: step(981, 1), 9911: step(991, 1),
                    200091001: step(200091000, 1000), 5: step(4, 3)}
    assert A.cumulative_needs(Steps()) == {9710: ("achv_cum", "cum_daily_done", 1), 9711: ("achv_cum", "cum_daily_done", 90), 9811: ("achv_cum", "cum_daily_done", 1),
                                           9812: ("achv_cum", "cum_daily_done", 90), 9911: ("achv_cum", "cum_daily_done", 1), 200091001: ("gained_items", "8351", 1000)}
    s = state(items={}, item_slot_next=1)
    for item, amount in ((8351, 10), (8351, 15), (POTION, 3)):
        B.grant(s, B.Rules(D), item, amount, False)
    B.take(s, 8351, 20)                                             # 花掉的不减
    assert s["gained_items"] == {"8351": 25}
