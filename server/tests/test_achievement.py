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
from server.tests.test_role_training import Design as Base, Legacy, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
POTION = 700
TABLES["item"][POTION] = {"_class": 2, "_setting": 14, "_storage_stack": 99}
TABLES["role"][66] = role(66, 66)


def row(i, kind=0, rid=0, amount=0, point=0, note=0):
    return {"_id": i, "_rewardType": kind, "_rewardID": rid, "_rewardAmount": amount, "_rewardPoint": point, "_achvNotification": note}


TABLES["achievement"] = {r["_id"]: r for r in (row(1, 1, 16, 500, 10), row(2, 2, POTION, 3, 5), row(3, 3, 66, 2, 0), row(4), row(5, 7, 9, 1), row(6, 6, 1, 9),
                                               row(7, 5, 1, 3000), row(8, 1, 16, 1), row(9, 1, 16, 1))}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


D = Design()


def setup(done=(1, 2, 3, 4, 5, 6, 7), **extra):
    s = state(roles_owned=[201], achievements={str(i): 100 + i for i in done}, items={}, item_slot_next=1, currencies={"16": [0, 0]})
    s.update(extra)
    return s


def test_rewards_points_and_unclaimed_come_from_the_mobile_table():
    assert A.reward_of(D, 1) == (1, 16, 500) and A.reward_of(D, 4) is None and A.reward_of(D, 5) is None and A.reward_of(D, 99) is None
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
    with pytest.raises(A.Refused):
        A.claim(D, s, 1)                                             # 已经领过
    full = setup(done=(2,), items={str(i): {"a": 1, "slot": i, "bp": 3} for i in range(1, 151)}, item_slot_next=151)
    with pytest.raises(A.Refused):
        A.claim(D, full, 2)                                          # 倉庫满了


def test_claim_all_skips_manual_ids_and_the_ones_that_do_not_fit():
    s = setup(roles_owned=list(range(1, 50)) + [201])
    done, results = A.claim_all(D, s, skip={2})
    assert done == [1, 6, 7] and len(results) == 3                   # 2 手动；3 角色栏放不下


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
    assert call(s, N.REWARD, [1])[0].u32 == ((36,), (3,)) and call(s, N.REWARD, [99])[0].u32 == ((36,), (3,)) and s == before
    legacy = AchLegacy()
    out = call(s, N.REWARD_ALL, legacy=legacy)
    order = cmds(out)
    assert order.index((C_ROLE, 513)) < order.index((C_ACHIEVEMENT, 37)) and (C_BACKPACK, 145) not in order            # 2 是手动的
    assert json.loads(out[-1].strs[0][0]) == {"all_success": 1, "list": [3, 6, 7]} and len(legacy.claimed) == 1
    assert call(s, N.EXCHANGE)[0].u32 == ((38,), (0,)) and call(s, N.SHARING)[0].u32 == ((39,), (0,))
