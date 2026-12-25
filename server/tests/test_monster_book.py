"""魔獣図鑑 + 戦闘手帳：同步应答和战斗中的登记 / 计数。"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_MONSTER_BOOK, S_MONSTER_BOOK              # noqa: E402
from server.modules import monster_book as N                       # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402


def run(session, cmd):
    r = Router()
    N.register(r)
    out = r.dispatch(Ctx(FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), session),
                     Rpc.make(S_MONSTER_BOOK, u32=[[cmd], []], strs=[[]]))
    assert all(o.index == C_MONSTER_BOOK for o in out)
    return [(o.u32, o.strs[0][0]) for o in out]


def test_sync():
    s = {"monster_book": {"meet": {"100099": 2}, "watch": {"100099": True}}, "combat_stats": {"total": 3, "sbreak": 5}}
    assert run(s, 256) == [(((512,), (1,)), '{"data":{"100099":2}}')]
    assert run(s, 257) == [(((513,), (1,)), '{"data":{"100099":true}}')]
    assert run(s, 258) == [(((516,), ()), "[3,0,0,0,0,0,0,0,0,5,0,0,0,0,0]")]
    assert run({}, 256) == [(((512,), (1,)), '{"data":{}}')]


def test_large_list_is_split_and_last_piece_flagged():
    s = {"monster_book": {"meet": {str(100000 + i): 1 for i in range(6000)}}}
    out = run(s, 256)
    assert len(out) > 1 and [u[1] for u, _ in out] == [(0,)] * (len(out) - 1) + [(1,)]
    assert json.loads("".join(t for _, t in out))["data"] == s["monster_book"]["meet"]


def test_battle_registration():
    book, stats, known = {}, {}, {100099, 100101}
    assert N.count(stats, {"total": 1, "common": 1}) == [([[517], []], [["[1,1,0,0,0,0,0,0,0,0,0,0,0,0,0]"]])]
    assert N.meet(book, known, [100101, 100099, 100099, 990300]) == [
        ([[514], [100099, 1]], [[]]), ([[514], [100101, 1]], [[]])]          # 图鉴没有的 990300 不记遭遇
    assert N.watch(book, 100099) == [([[515], [100099]], [[]])]              # アナライズ
    assert N.watch(book, 990300) == [([[515], [990300]], [[]])]              # 没有图鉴条目也登记
    assert N.watch(book, 100099) == []                                       # 已登记不再推
    assert book == {"meet": {"100099": 1, "100101": 1}, "watch": {"100099": True, "990300": True}}
    assert N.record(stats)[:2] == [1, 1]
    assert N.best_rank(stats, 5) == [([[517], []], [["[0,0,0,0,0,0,0,0,0,0,0,0,0,0,5]"]])]
    assert N.best_rank(stats, 8) == [] and N.best_rank(stats, 3) and stats["arena_rank"] == 3


def test_other_modules_report_what_to_count():
    s = {"combat_stats": {"dungeon": 4}}
    ctx, events = Ctx(FixedClock(datetime(2026, 11, 7, tzinfo=timezone.utc)), s), Events()
    N.subscribe(events)
    events.emit("combat", ctx, what={"dungeon": 1})
    ctx.commit()
    assert s["combat_stats"] == {"dungeon": 5} and [o.u32 for o in ctx.out] == [((517,), ())] and json.loads(ctx.out[0].strs[0][0])[4] == 1


def test_how_a_battle_opened_decides_what_is_counted():
    assert [N.opening({"_combatState": n}) for n in (4, 0, 1, 2, 3)] == [{"common": 1}, {"common": 1}, {"breach": 1}, {"common": 1, "initiative": 1}, {"common": 1, "enemy_ambush": 1}]
