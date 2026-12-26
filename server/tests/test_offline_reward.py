"""放置ボーナス和 APボーナス（services / modules offline_reward、limited_reward）。不依赖游戏数据，表是假的。"""
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_ENERGY, C_LIMITED_REWARD, C_MAIL, C_OFFLINE_REWARD, S_LIMITED_REWARD, S_OFFLINE_REWARD   # noqa: E402
from server.modules import limited_reward, offline_reward          # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import offline_reward as OR                   # noqa: E402
from server.services.mail import MAILBOX_CAP                       # noqa: E402

JST = timezone(timedelta(hours=9))
STAR = 1116
TABLES = {
    "giftbox": {gid: {"_typeData": [1, 2], "_pidData": [16, STAR], "_amountData": [n, 5]} for start, n in ((OR.FREE_GIFT, 1000), (OR.HIGH_GIFT, 5000)) for gid in range(start + 1, start + 61, 5)},
    "item": {STAR: {"_id": STAR, "_class": 0, "_type": 0, "_storage_stack": 9999}},
    "text_jp": {OR.SUBJECT: {"_text": "高級放置ボーナス配信"}, OR.CONTENT: {"_text": "本文"}, 2002101: {"_text": "放置ボーナス"}},
    "limited_reward": {1: {"_startTimeStr": "120000", "_endTimeStr": "140000", "_energy": 50}, 2: {"_startTimeStr": "180000", "_endTimeStr": "200000", "_energy": 50}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def at(hour, minute=0, day=23):
    return datetime(2026, 12, day, hour, minute, tzinfo=JST)


@pytest.fixture
def call():
    s, router = {"currencies": {}, "items": {}, "mails": []}, Router()
    offline_reward.register(router)
    limited_reward.register(router)

    def send(cmd, *args, now, index=S_OFFLINE_REWARD):
        ints = {"s32": [list(args)], "u32": [[cmd]]} if index == S_OFFLINE_REWARD else {"u32": [[cmd], list(args)], "u64": [[9]]}
        return router.dispatch(Ctx(FixedClock(now), s, design=Design()), Rpc.make(index, **ints))
    send.s = s
    return send


def paid(call, now):
    OR.unlock(OR.roll(Design(), call.s, now), now)


def test_one_box_an_hour_from_six_to_eighteen(call):
    paid(call, at(7))
    data = json.loads(call(1, now=at(9, 30))[0].strs[0][0])
    assert (data["offline_time_acc"], data["reset_remain_time"], data["reward_period_hours"]) == (12600, 86400 - 12600, 12) and data["high_time_stamp"]
    out = call(2, 0, now=at(9, 30))
    assert [m.index for m in out] == [C_BACKPACK, C_CURRENCY, C_OFFLINE_REWARD]
    got = json.loads(out[-1].strs[0][0])
    assert got["free_gift_dict"] == {str(OR.FREE_GIFT + 1): 1} and got["high_gift_dict"] == {str(OR.HIGH_GIFT + 1): 1} and got["free_reward_status"] == {"1": True} and got["reward_index"] == 0
    assert call.s["currencies"]["16"] == [6000, 0]
    for index in (0, 3, 99):                                       # 领过的、没到点的、没有的：回一份同步
        assert call(2, index, now=at(9, 30))[0].u32[0] == (17,)
    call(2, OR.ALL, now=at(9, 30))
    assert call.s["currencies"]["16"] == [18000, 0]
    call(2, OR.ALL, now=at(3, day=24))                             # 6 点前还是同一天
    assert call.s["currencies"]["16"] == [72000, 0] and sum(rec["a"] for rec in call.s["items"].values()) == 120


def test_unclaimed_high_boxes_are_mailed_the_next_day(call):
    paid(call, at(7))
    call(2, OR.ALL, now=at(7))
    call.s["mails"] = [{"uid": str(i)} for i in range(MAILBOX_CAP)]
    assert len(call(1, now=at(6, day=25))) == 1 and call.s[OR.KEY]["owed"]
    call.s["mails"] = []
    out = call(1, now=at(7, day=25))
    [mail] = call.s["mails"]
    assert out[-1].index == C_MAIL and mail["subject"] == "高級放置ボーナス配信" and (mail["currencies"], mail["items"]) == ({"16": 55000}, {str(STAR): 55}) and mail["ts"]
    call(1, now=at(8, day=25))
    assert len(call.s["mails"]) == 1


def test_a_save_from_when_the_high_boxes_were_free(call):
    call.s[OR.KEY] = {"day": "2026-12-23", "free": [], "high": [0], "owed": []}
    paid(call, at(9))
    assert len(json.loads(call(2, OR.ALL, now=at(9, 20))[-1].strs[0][0])["high_gift_dict"]) == 2


def test_high_boxes_need_the_day_pass_which_also_opens_the_hours_already_past(call):
    assert json.loads(call(1, now=at(9))[0].strs[0][0])["high_time_stamp"] == 0
    got = json.loads(call(2, OR.ALL, now=at(9))[-1].strs[0][0])
    assert len(got["free_gift_dict"]) == 3 and not got["high_gift_dict"]
    paid(call, at(9, 10))
    got = json.loads(call(2, OR.ALL, now=at(9, 20))[-1].strs[0][0])
    assert not got["free_gift_dict"] and len(got["high_gift_dict"]) == 3
    call.s[OR.KEY]["high"] = list(range(12))
    call(1, now=at(7, day=24))
    call(1, now=at(7, day=25))
    assert not call.s["mails"] and not call.s[OR.KEY]["paid"]                                        # 第二天没买：不寄


def test_a_full_bag_sends_the_boxes_by_mail(call, monkeypatch):
    paid(call, at(7))
    monkeypatch.setattr(OR, "bag_fits", lambda *a: False)
    out = call(2, OR.ALL, now=at(8))
    assert [m.index for m in out] == [C_OFFLINE_REWARD, C_MAIL] and call.s["mails"][0]["currencies"] == {"16": 12000} and not call.s["items"]
    call.s["mails"] = [{}] * MAILBOX_CAP
    assert call(2, OR.ALL, now=at(9))[0].u32[0] == (17,) and call.s[OR.KEY]["free"] == [0, 1]


def test_ap_bonus_once_in_each_window(call, monkeypatch):
    given = []
    monkeypatch.setattr(limited_reward.EN, "Rules", lambda design: None)
    monkeypatch.setattr(limited_reward.EN, "grant", lambda s, rules, t, n, now: (given.append((t, n)), ["{}"]))
    take = lambda rid, now: call(2, rid, now=now, index=S_LIMITED_REWARD)
    out = take(1, at(12))
    assert [m.index for m in out] == [C_ENERGY, C_LIMITED_REWARD] and out[-1].u32[1] == (0, 1, int(at(12).timestamp()) + 9 * 3600) and out[-1].u64 == ((9,),)
    for rid, now in ((1, at(13)), (2, at(13)), (3, at(13)), (2, at(20, 1)), (1, at(11, 59, 24))):
        assert take(rid, now)[-1].u32[1] == (18,)
    take(2, at(18, 30))
    take(1, at(12, 0, 24))
    assert given == [(1, 50)] * 3
    data = json.loads(call(1, now=at(13), index=S_LIMITED_REWARD)[0].strs[0][0])
    assert data["received_time"] == {"1": int(at(12, 0, 24).timestamp()) + 9 * 3600, "2": int(at(18, 30).timestamp()) + 9 * 3600}


def test_the_client_switch_is_added_once():
    spec = importlib.util.spec_from_file_location("t_system_switch", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "design", "system_switch.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = [{"_name": "PlayerMail", "_params": ["", ""], "_id": 7}]
    assert module.convert(rows) == ["OfflineReward"] and module.convert(rows) == []
    assert rows[1:] == [{"_name": "OfflineReward", "_params": ["", ""], "_id": 8}]
