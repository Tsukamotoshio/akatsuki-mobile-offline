"""背包：叠加按表、探索中进リュック、扣除、石英镜像、全量同步分片。"""
import copy
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, S_BACKPACK                      # noqa: E402
from server.modules import backpack as N                           # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402

POTION, ORE, SWORD, QUARTZ, BLUEPRINT, CUBE = 100, 200, 300, 400, 500, 600


class Design:
    def table(self, name):
        return {
            "item": {
                POTION: {"_class": 2, "_setting": 17, "_backpack_stack": 5, "_storage_stack": 999, "_sell": 10},
                ORE: {"_class": 3, "_setting": 17, "_backpack_stack": 999, "_storage_stack": 999, "_sell": 5, "_sellCost": 77},
                SWORD: {"_class": 12, "_setting": 14, "_backpack_stack": 1, "_storage_stack": 1},
                QUARTZ: {"_class": 6, "_setting": 28, "_backpack_stack": 1, "_storage_stack": 999},
                BLUEPRINT: {"_class": 0, "_setting": 24, "_backpack_stack": 1, "_storage_stack": 99},
                CUBE: {"_class": 8, "_setting": 22, "_backpack_stack": 1, "_storage_stack": 999},
            },
            "cost": {77: {"_currType": [0], "_currAmount": [0], "_itemId": [BLUEPRINT], "_itemAmount": [2]}},
            "item_setting": {22: {"_backpack_group": 4}, 14: {"_backpack_group": 2}, 17: {"_backpack_group": 1}, 24: {"_backpack_group": 0},
                             28: {"_backpack_group": 0}},
        }.get(name, {})                                                  # 用不到的表（装备、强化行……）给空的


R = N.Rules(Design())


def test_grant_stacks_by_table_and_routes_rucksack():
    s = {}
    N.grant(s, R, POTION, 3, in_dungeon=False)
    N.grant(s, R, POTION, 7, in_dungeon=True)                     # リュック叠 5：两格
    N.grant(s, R, BLUEPRINT, 2, in_dungeon=True)                  # _backpack_group 0：探索中也进倉庫
    N.grant(s, R, SWORD, 2, in_dungeon=False)                     # 一件一格
    by = {(N.key_iid(k), r["bp"]): r["a"] for k, r in s["items"].items() if r["bp"] != 4}
    assert by == {(POTION, 3): 3, (POTION, 2): 2, (BLUEPRINT, 3): 2}
    assert sorted(r["a"] for k, r in s["items"].items() if N.key_iid(k) == POTION and r["bp"] == 2) == [2, 5]
    assert [r["a"] for k, r in s["items"].items() if N.key_iid(k) == SWORD] == [1, 1]
    assert N.count(s, POTION) == 10 and s["item_slot_next"] == 7


def test_take_prefers_storage_and_deletes_with_id_zero():
    s = {}
    N.grant(s, R, POTION, 2, in_dungeon=True)
    N.grant(s, R, POTION, 3, in_dungeon=False)
    assert N.take(s, POTION, 9) == (False, [])
    ok, changes = N.take(s, POTION, 4)
    assert ok and [(c[0], c[2], c[3]) for c in changes] == [([3], 0, 0), ([2], POTION, 1)]
    assert N.count(s, POTION) == 1


def test_quartz_mirror_and_equipped():
    s = {}
    N.grant(s, R, QUARTZ, 2, in_dungeon=False)
    [(k, rec)] = s["items"].items()
    assert rec == {"a": 2, "bp": 8, "loc": 3, "slot": 1}
    assert N.push_types(rec, set()) == [8, 3] and N.push_types(rec, {1}) == [8]
    assert N.count(s, QUARTZ, {1}) == 0                          # 装着的不算持有
    N.grant(s, R, QUARTZ, 1, in_dungeon=False, equipped={1})      # 不并进装着的那条
    assert len(s["items"]) == 2


def test_take_slot_and_instance_grant():
    s = {}
    N.grant(s, R, SWORD, 1, in_dungeon=False, attr={"enhancement": {"lv": 3}})
    assert s["items"][str(SWORD)]["attr"]["enhancement"] == {"lv": 3, "equipped_times": -1, "max_equipped_times": -1, "level": {"lv": 0, "xp": 0}}
    assert N.take_slot(s, 1, 2) == (False, [])
    assert N.take_slot(s, 1, 1)[0] and s["items"] == {}


def test_sync_reply_chunks_and_info():
    s = {"items": {str(ORE): {"a": 5, "slot": 1, "bp": 5}}, "backpack_buys": {"2": 2}}
    r = Router()
    N.register(r)
    out = r.dispatch(Ctx(FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), s),
                     Rpc.make(S_BACKPACK, u32=[[81], []], u64=[[46]], strs=[[]]))
    assert [(o.index, o.u32, o.u64) for o in out] == [(C_BACKPACK, ((82,), (0, 1)), ((46,),))]
    body, info = out[0].strs[0]
    assert json.loads(body) == {"backpack_type": {"5": {"sid": {"1": {"sid": 1, "iid": ORE, "amount": 5,
                                                                      "uid": "item-1", "attr": {}}}}}}
    assert json.loads(info)[:2] == [[20, 0, 20, 0], [160, 1, 110, 2]]


def run(session, cmd, args=()):
    r = Router()
    N.register(r)
    return r.dispatch(Ctx(FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), session),
                      Rpc.make(S_BACKPACK, u32=[[cmd], list(args)], u64=[[7]], strs=[[]]))


def test_sync_on_new_save():
    out = run({}, 81)                                              # 新号：会话里没有 items 键
    assert [o.u32 for o in out] == [((82,), (0, 1))] and json.loads(out[0].strs[0][0]) == {"backpack_type": {}}


def run_rpc(session, cmd, args=(), text=None):
    r = Router()
    N.register(r)
    return r.dispatch(Ctx(FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), session, design=Design()),
                      Rpc.make(S_BACKPACK, u32=[[cmd], list(args)], u64=[[7]], strs=[[text]] if text else [[]]))


def replies(out, cmd):
    return [o.u32[1] for o in out if o.u32[0] == (cmd,)]


def test_buy_capacity():
    s = {"currencies": {"1": [100, 0]}}
    assert replies(run_rpc(s, 29, [2]), 30) == [(0, 0)]                      # 倉庫 +5，扣 70 BC
    assert s["backpack_buys"] == {"2": 1} and s["currencies"]["1"] == [30, 0]
    assert replies(run_rpc(s, 29, [2]), 30) == [(0, 200)] and s["currencies"]["1"] == [30, 0]     # BC 不够：不扣
    s = {"currencies": {"1": [9999, 0]}, "backpack_buys": {"1": 20}}
    assert replies(run_rpc(s, 29, [1]), 30) == [(0, 19)] and s["currencies"]["1"] == [9999, 0]   # 到上限
    assert replies(run_rpc(s, 29, [6]), 30) == [(0, 19)]                     # キューブ不能买


def test_sell_all_or_nothing():
    s = {}
    N.grant(s, R, POTION, 3, in_dungeon=False)                                  # 槽 1
    N.grant(s, R, ORE, 2, in_dungeon=False)                                     # 槽 2
    assert replies(run_rpc(s, 3, [2], json.dumps({"1": 1, "2": 5})), 4) == [(0, 23)]
    assert N.count(s, POTION) == 3 and N.count(s, ORE) == 2                     # 一格不对就都不卖
    assert replies(run_rpc(s, 3, [2], json.dumps({"1": 2, "2": 2})), 4) == [(0, 0)]
    assert N.count(s, POTION) == 1 and N.count(s, ORE) == 0
    assert s["currencies"]["16"] == [2 * 10 + 2 * 5, 0] and N.count(s, BLUEPRINT) == 4   # 米拉 + cost 行的物品


def test_exchange_and_drop():
    s = {}
    N.grant(s, R, POTION, 7, in_dungeon=False)                                  # 倉庫 7（槽 1）
    assert replies(run_rpc(s, 25, [2, 1, 1, 7]), 26) == [(0, 0)]                # 进リュック：叠 5 → 两格
    assert sorted(r["a"] for r in s["items"].values() if r["bp"] == 2) == [2, 5]
    assert replies(run_rpc(s, 25, [2, 1, 99, 1]), 26) == [(0, 13)]              # 没有这格
    N.grant(s, R, BLUEPRINT, 1, in_dungeon=False)
    slot = s["items"][str(BLUEPRINT)]["slot"]
    assert replies(run_rpc(s, 25, [2, 1, slot, 1]), 26) == [(0, 21)]            # 不能进リュック
    ruck = [r["slot"] for r in s["items"].values() if r["bp"] == 2]
    out = run_rpc(s, 23, [1, *ruck])
    assert replies(out, 24) == [(0, 0)] and sorted(json.loads(out[-1].strs[0][0])) == [[POTION, 2], [POTION, 5]]
    assert N.count(s, POTION) == 0


def test_exchange_refuses_when_target_full():
    s = {"items": {str(9000 + i): {"a": 1, "slot": 100 + i, "bp": 2} for i in range(20)}}   # リュック 20 格满
    N.grant(s, R, POTION, 1, in_dungeon=False)
    slot = s["items"][str(POTION)]["slot"]
    assert replies(run_rpc(s, 25, [2, 1, slot, 1]), 26) == [(0, 34)] and s["items"][str(POTION)]["bp"] == 3


def test_bridge_keeps_legacy_signatures():
    """旧调用方按关键字传 push= / attr=，返回值语义：grant 返回持有数、take 返回是否成功、remove 返回删掉的数量。"""
    try:
        from server import legacy_bridge as B
        import items as IT
        import quests as Q
    except Exception as e:                                         # CI 没有旧实现的运行数据
        import pytest
        pytest.skip("旧实现导入失败：%r" % e)

    class Conn:
        def __init__(self):
            self.state, self.pushed = {}, []

        def push(self, index, **kw):
            self.pushed.append(kw)

    saved = {n: getattr(IT, n) for n in ("grant", "take", "remove", "take_slot", "count", "bag_for_item",
                                          "push_types", "sync_json", "move_rucksack_to_storage", "migrate_bags")}
    persist = Q.persist
    try:
        B.install_backpack(Design())
        Q.persist = lambda conn: None
        c = Conn()
        assert IT.grant(c, POTION, 3, push=False) == 3 and c.pushed == []
        assert IT.grant(c, SWORD, 1, push=True, attr={"x": 1}) == 1 and len(c.pushed) == 1
        assert IT.take(c, POTION, 5) is False and IT.take(c, POTION, 2) is True
        assert IT.remove(c, POTION, push=False) == 1 and IT.count(c, POTION) == 0
        c.state["bag_v2_migrated"] = True                          # 登录时的整理不动リュック
        split = "%d@2" % POTION
        for first, second in ((3, 2), (2, 3), (2, 2)):             # 首条、拆出来的那条各在哪个包
            c.state["items"] = {str(POTION): {"a": 50, "slot": 1, "bp": first}, split: {"a": 5, "slot": 2, "bp": second}}
            IT.migrate_bags(c)
            assert sorted((r["slot"], r["a"], r["bp"]) for r in c.state["items"].values()) == [(1, 50, first), (2, 5, second)]
    finally:
        for n, f in saved.items():
            setattr(IT, n, f)
        Q.persist = persist


def test_exchange_merges_even_when_target_over_capacity():
    s = {"items": {str(9000 + i): {"a": 1, "slot": 100 + i, "bp": 3} for i in range(151)}}  # 倉庫 151 / 150
    N.grant(s, R, POTION, 2, in_dungeon=False)                                  # 倉庫已有一叠
    N.grant(s, R, POTION, 1, in_dungeon=True)                                   # リュック 1
    ruck = next(r["slot"] for r in s["items"].values() if r["bp"] == 2)
    assert replies(run_rpc(s, 25, [1, 2, ruck, 1]), 26) == [(0, 0)]             # 叠进已有一格：不占新格
    assert N.count(s, POTION) == 3 and not any(r["bp"] == 2 for r in s["items"].values())


def test_sell_and_drop_only_rucksack_or_storage():
    s = {}
    N.grant(s, R, QUARTZ, 1, in_dungeon=False)
    assert replies(run_rpc(s, 3, [5], json.dumps({"1": 1})), 4) == [(0, 10)]
    assert replies(run_rpc(s, 23, [5, 1]), 24) == [(0, 10)] and N.count(s, QUARTZ) == 1
    N.grant(s, R, POTION, 1, in_dungeon=True)
    slot = next(r["slot"] for r in s["items"].values() if r["bp"] == 2)
    assert replies(run_rpc(s, 23, [1, slot, slot]), 24) == [(0, 0)]             # 同一格写两次


def test_own_bags_never_go_to_rucksack():
    s = {}
    N.grant(s, R, CUBE, 1, in_dungeon=True)
    assert [r["bp"] for r in s["items"].values()] == [6]


def test_sell_with_a_body_that_is_not_a_slot_map_still_replies_and_keeps_the_save():
    for text in ("[]", "1,2", "999999", '{"1": 1e999}'):          # 修之前：json 解析 / 取 items 抛异常，不回包
        s = {"items": {str(POTION): {"a": 3, "slot": 1, "bp": 3}}, "item_slot_next": 2, "currencies": {"16": [0, 0]}}
        before = copy.deepcopy(s)
        out = run_rpc(s, 3, [3], text)
        assert replies(out, 4) and {k: v for k, v in s.items() if v} == before, text          # 空的 backpack_buys 是读的时候补的
