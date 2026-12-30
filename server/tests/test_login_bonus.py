"""登录奖励（services/login_bonus 和 modules/login_bonus）：换日推进、每天领一次（发邮件）、同步 JSON。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import JST, FixedClock                      # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_LOGIN_BONUS, S_LOGIN_BONUS                # noqa: E402
from server.modules import login_bonus as N                        # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import login_bonus as LB                      # noqa: E402

TABLES = {"login_bonus": {i: {"_id": i, "_group": 2, "_day": i, "_mail": 900 + i} for i in (1, 2, 3)} | {99: {"_id": 99, "_group": 90, "_day": 1, "_mail": 951}},
          "mail": {901: {"_gift": 5001}, 902: {"_gift": 5002}, 903: {"_gift": 0}, 951: {"_gift": 9}}}


class Design:
    def table(self, name):
        return TABLES[name]

    def row(self, name, rid):
        return TABLES[name].get(rid)


D = Design()
T0 = datetime(2026, 11, 17, 7, 0, tzinfo=JST)                       # 业务日 11-17（06:00 之后）


def at(days=0, hour=7):
    return (T0 + timedelta(days=days)).replace(hour=hour)


def test_only_displayed_groups_that_have_rows_are_open():
    assert LB.groups(D) == [2] and LB.final_day(D, 2) == 3


def test_days_advance_once_per_business_day_and_cap_at_the_last_day():
    s = {}
    LB.roll(D, s, at())
    assert s["login_bonus"]["groups"]["2"] == {"day": 1, "checked": 0}
    LB.roll(D, s, at(hour=23))                                        # 同一业务日：不变
    LB.roll(D, s, at(1, 5))                                           # 第二天 05:00 还是前一个业务日
    assert s["login_bonus"]["groups"]["2"]["day"] == 1
    LB.roll(D, s, at(1, 6))
    assert s["login_bonus"]["groups"]["2"]["day"] == 2
    for n in range(2, 6):
        LB.roll(D, s, at(n))
    assert s["login_bonus"]["groups"]["2"]["day"] == 3


def test_check_sends_one_mail_per_day_and_is_idempotent():
    s = {}
    assert LB.check(D, s, 2, at()) and [m["uid"] for m in s["mails"]] == ["login-2-1"] and s["mails"][0]["giftbox"] == 5001
    assert LB.check(D, s, 2, at(hour=20)) and len(s["mails"]) == 1                    # 当天再点：成功但不重发
    assert LB.check(D, s, 2, at(1)) and [m["giftbox"] for m in s["mails"]] == [5001, 5002]
    assert not LB.check(D, s, 2, at(2)) and len(s["mails"]) == 2                      # 第 3 天没有礼盒：失败不发
    assert not LB.check(D, s, 8, at()) and not LB.check(D, s, 90, at())               # 没开放的组


def test_sync_json_marks_checked_and_gives_the_seconds_to_the_next_reset():
    s = {}
    first = json.loads(LB.sync_json(D, s, at()))
    group = first["group_data"][0]
    assert (group["group"], group["day_count"], group["checked"], first["active"], first["second"]) == (2, 1, 0, 1, 23 * 3600)
    LB.check(D, s, 2, at())
    assert json.loads(LB.sync_json(D, s, at()))["group_data"][0]["checked"] == 1
    assert json.loads(LB.sync_json(D, s, at(1)))["group_data"][0]["checked"] == 0      # 第二天又没领


def call(session, cmd, ints=(), now=None):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(now or at()), session, design=D)
    return router.dispatch(ctx, Rpc.make(S_LOGIN_BONUS, u32=[[cmd], list(ints)], u64=[[41]]))


def test_routes_echo_the_id_and_reply_in_the_client_shapes():
    session = {}
    out = call(session, N.SYNC)
    assert out[0].u32 == ((2,), (0,)) and out[0].u64 == ((41,),) and json.loads(out[0].strs[0][0])["group_data"][0]["group"] == 2
    out = call(session, N.CHECKED, [2])
    assert out[0].u32 == ((18,), (0, 2)) and len(session["mails"]) == 1
    assert call(session, N.CHECKED, [8])[0].u32 == ((18,), (1, 8))
    assert call(session, N.BEGINNER)[0].u32 == ((34,), (0,))


def test_an_old_format_save_continues_without_skipping_a_day():
    s = {"login_bonus": {"cycle": LB.cycle_of(at()), "groups": {"2": {"day": 2, "checked": 2}, "8": {"day": 9, "checked": 9}}}}
    group = json.loads(LB.sync_json(D, s, at()))["group_data"][0]
    assert (group["day_count"], group["checked"]) == (2, 1)                           # 同一业务日：不推进，已领的还认
    assert json.loads(LB.sync_json(D, s, at(1)))["group_data"][0]["day_count"] == 3


def test_a_newly_opened_group_starts_on_day_one_even_on_a_rollover_day():
    s = {"login_bonus": {"cycle": LB.cycle_of(at()) - 1, "groups": {}}}
    LB.roll(D, s, at())
    assert s["login_bonus"]["groups"]["2"] == {"day": 1, "checked": 0}


def test_a_full_mailbox_refuses_the_claim_without_marking_it():
    s = {"mails": [{"uid": str(i)} for i in range(100)]}
    assert not LB.check(D, s, 2, at()) and s["login_bonus"]["groups"]["2"]["checked"] == 0
    s["mails"].pop()
    assert LB.check(D, s, 2, at()) and s["login_bonus"]["groups"]["2"]["checked"] == 1


def test_the_banner_shows_once_per_login():
    seen = lambda session: json.loads(call(session, N.SYNC)[0].strs[0][0])["l_checked"]
    session = {}
    assert seen(session) == 0
    call(session, N.BEGINNER)
    assert seen(session) == 1 and seen({}) == 0
