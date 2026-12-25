"""フェスティバル：同步、开始（只记第一次）、进度的来源、领任务和阶段奖励。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BEGINNER_CARNIVAL, C_CURRENCY, S_BEGINNER_CARNIVAL    # noqa: E402
from server.modules import beginner_carnival as N                  # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import beginner_carnival as BC               # noqa: E402

T0 = datetime(2026, 11, 11, 3, 0, tzinfo=timezone.utc)


def achievement(aid, need, kind, rid, n):
    return {"_id": aid, "_achvType": 8, "_checkCount": need, "_rewardType": kind, "_rewardID": rid, "_rewardAmount": n}


class Design:
    """每个阶段 4 类 × 3 个任务，成就号 = 1000 + 任务号，门槛 1、2、3；任务的奖励是 100 米拉。"""
    def __init__(self):
        tasks = {d * 100 + c * 10 + o: {"_day": d, "_type": 1, "_category": c, "_order": o, "_achievement": 1000 + d * 100 + c * 10 + o, "_reward": 0}
                 for d in range(1, 8) for c in range(1, 5) for o in range(1, 4)}
        stages = {d * 100: {"_day": d, "_type": 2, "_category": 0, "_order": 0, "_achievement": 0, "_reward": 1} for d in range(1, 8)}
        self.tables = {"beginner_carnival": {**tasks, **stages}, "achievement": {r["_achievement"]: achievement(r["_achievement"], r["_order"], 1, 16, 100) for r in tasks.values()},
                       "giftbox": {}, "itemdrop": {}}

    def table(self, name):
        return self.tables[name]

    def row(self, name, i):
        return self.tables[name].get(i)


@pytest.fixture(autouse=True)
def patch(monkeypatch):
    global monkey
    monkey = monkeypatch


def setup(**session):
    router, legacy = Router(), {}
    monkey.setattr(N.AN, "run", lambda ctx: None)                    # 成就的结算在 test_achievement_count
    claimed = []
    monkey.setattr(N.AN, "claimed", lambda ctx, ids: claimed.extend(ids))
    N.register(router)

    def call(cmd, *ints, at=T0):
        ctx = Ctx(FixedClock(at), session, design=Design(), legacy=legacy)
        return router.dispatch(ctx, Rpc.make(S_BEGINNER_CARNIVAL, u32=[[cmd], list(ints)], u64=[[283]]))
    return call, session, claimed


def test_sync_and_start_once():
    call, session, _ = setup()
    [s] = call(N.SYNC)
    assert s.index == C_BEGINNER_CARNIVAL and s.u32 == ((17,), (0,)) and s.u64 == ((283,),)
    assert json.loads(s.strs[0][0]) == {"start_time": 0, "remain_time": 0, "received_table": {}}
    assert not session.get("beginner_carnival")                     # 只是同步不产生存档内容
    [s] = call(N.START)
    assert s.u32 == ((19,), (0,)) and json.loads(s.strs[0][0])["start_time"] == int(T0.timestamp())
    [s] = call(N.START, at=T0 + timedelta(days=2))                  # 再发开始：时间不变
    assert json.loads(s.strs[0][0])["start_time"] == int(T0.timestamp()) == session["beginner_carnival"]["start"]


def test_task_reward_needs_the_achievement_and_is_paid_once():
    call, session, claimed = setup(achievements={})
    assert call(N.RECEIVE, 111)[-1].u32 == ((18,), (18, 111, 0)) and not session.get("beginner_carnival")
    session["achievements"]["1111"] = 1
    out = call(N.RECEIVE, 111)
    assert [m.index for m in out] == [C_CURRENCY, C_BEGINNER_CARNIVAL] and out[-1].u32 == ((18,), (0, 111, int(T0.timestamp())))
    assert session["achv_rewarded"] == [1111] == claimed and BC.CUR.get(session, 16) == 100
    assert call(N.RECEIVE, 111)[-1].u32[1][0] == 18 and BC.CUR.get(session, 16) == 100
    assert call(N.RECEIVE, 9999)[-1].u32[1][0] == 18


def test_task_already_paid_elsewhere_only_gets_marked():
    call, session, _ = setup(achievements={"1111": 1}, achv_rewarded=[1111])
    assert call(N.RECEIVE, 111)[-1].u32[1][0] == 0 and BC.CUR.get(session, 16) == 0
    assert "111" in session["beginner_carnival"]["received"] and call(N.RECEIVE, 111)[-1].u32[1][0] == 18


def test_stage_reward_needs_every_task_of_the_stage(monkeypatch):
    monkeypatch.setattr(BC.Rewards, "resolve", lambda self, gid, force: {"currency": {16: 7}, "items": {}, "roles": {}})
    done = {str(1000 + 200 + c * 10 + o): 1 for c in range(1, 5) for o in range(1, 4)}
    call, session, _ = setup(achievements={k: v for k, v in done.items() if k != "1243"})
    assert call(N.RECEIVE, 200)[-1].u32[1][0] == 18
    session["achievements"] = done
    assert call(N.RECEIVE, 200)[-1].u32[1][0] == 0 and BC.CUR.get(session, 16) == 7
    assert call(N.RECEIVE, 200)[-1].u32[1][0] == 18 and BC.CUR.get(session, 16) == 7


def test_progress_sources(monkeypatch):
    monkeypatch.setattr(BC, "instances", lambda s: [(1, "a", 1), (2, "b", 2), (3, "c", 3)])
    s = {"train_count": 4, "char_train_count": 6, "player_lv": 12, "raid_all": {"battles": 2, "total": 900}, "role_lv": {"a": {"lv": 30}, "b": {"lv": 29}},
         "achv_cum": {"cum_gacha_roles": 5, "cum_enhance_armor": 6}, "quests": {"103": {"status": BC.QS.COMPLETED}}}
    got = BC.progress(Design(), s, 8000)
    assert [got[1110 + i] for i in (1, 2, 3)] == [(0, 1), (1, 1), (0, 1)]                 # 任务完成了没有
    assert got[1310 + 1] == (6, 1) and got[1122] == (4, 2) and got[1131] == (5, 1) and got[1331] == (1, 1)
    assert [got[1220 + i] for i in (1, 2, 3)] == [(12, 5), (12, 10), (12, 20)]
    assert got[1411] == (2, 1) and got[1621] == (900, 1) and got[1611] == (8000, 1)
    assert [got[1520 + i][0] for i in (1, 2, 3)] == [0, 6, 0]
    assert len(got) == 84


def test_counters_of_one_action():
    assert BC.enhanced({"_class": 12, "_rarity": 3}) == ["enhance", "enhance_weapon", "enhance_blue"]
    assert BC.enhanced({"_class": 14, "_rarity": 4}) == ["enhance"]
    assert BC.remade({"_class": 12}) == ["remake", "remake_weapon"] and BC.remade({"_class": 13}) == ["remake"]
    row = lambda book, chapter, text, difficulty: {"_book": book, "_chapter": chapter, "_chapterStr": text, "_difficulty": difficulty}
    assert BC.stage_cleared(row(2, 5, 0, 0)) == ["melee_stage"] and BC.stage_cleared(row(1, 5, 19300, 2)) == ["material_stage"]
    assert BC.stage_cleared(row(0, 0, 0, 1)) == ["prologue_hard"]
    assert BC.stage_cleared(row(0, 0, 0, 2)) == BC.stage_cleared(row(0, 1, 0, 1)) == BC.stage_cleared(row(1, 5, 0, 0)) == []
