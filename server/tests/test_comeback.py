"""回归活动（services/comeback、modules/comeback）：离开满 14 天才算、入场券和选择券、关卡只对这个账号开、7 天的奖励邮件。不依赖游戏数据，表是假的。"""
import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.modules import comeback as N                          # noqa: E402
from server.services import bag as B                               # noqa: E402
from server.services import battle_flow as BF                      # noqa: E402
from server.services import comeback as CB                         # noqa: E402
from server.services import mail                                   # noqa: E402
from server.services import training_event as TE                   # noqa: E402
from server.tests.test_training_event import ITEMS_OFF, row        # noqa: E402

JST = timezone(timedelta(hours=9))
BACK = "2026-12-30"


def stage(te, day, **kw):
    return row(te, _book=3, _chapter=10009, _dateStart="202104%02d0000" % day, _dateEnd="202104302359", **kw)


TABLES = {
    "training_event": {r["_id"]: r for r in (
        row(1, _book=3, _chapter=10009, _dateStart="202012240000", _dateEnd="202012312359"),              # 同一章更早的一次，不是回归活动
        stage(21, 15, _consumItem=CB.TICKET), stage(22, 16, _consumItem=CB.TICKET), stage(31, 15, _cTrigger=900), stage(32, 15, _cTrigger=900))},
    "trigger": {900: {**ITEMS_OFF, "_cItemEnabled": True, "_cItem1Id": CB.CHOICE, "_cItem1Cmp": 1, "_cItem1Val": 1, "_id": 900}},
    "item": {i: {"_setting": 14, "_storage_stack": 9999} for i in CB.GIVEN},
    "login_bonus": {n: {"_group": CB.BONUS, "_day": n, "_mail": 500 + n} for n in range(1, 8)},
    "mail": {500 + n: {"_gift": 600 + n, "_subject": 1, "_content": 2} for n in range(1, 8)},
    "text_jp": {1: {"_text": "カムバックボーナス"}, 2: {"_text": "おかえりなさい"}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


@pytest.fixture
def design(monkeypatch):
    from server.services import schedule
    monkeypatch.setattr(schedule, "config", lambda: {"training_event": {}})
    return Design()


def state(**kw):
    return {"items": {}, "item_slot_next": 1, "mails": [], **kw}


def held(s):
    return [B.count(s, i) for i in (CB.TICKET, CB.CHOICE)]


def ctx_of(design, s, day=BACK, sent=None):
    now = datetime.fromisoformat(day + "T12:00:00").replace(tzinfo=JST)
    ctx = Ctx(FixedClock(now), s, design=design)
    ctx.send = lambda *a, **k: (sent if sent is not None else []).append((a, k))
    return ctx


def test_fourteen_days_away_counts_as_a_comeback():
    assert [CB.is_back(BACK, p) for p in ("2026-12-16", "2026-12-17", "2026-12-29", None)] == [True, False, False, False]


def test_the_stages_open_one_a_day_for_that_account_only(design):
    s = state(training_cleared={"21": 1, "1": 1, "7": 1}, qb_entrance={"21": 1, "5": 2})
    CB.start(design, s, BACK)
    assert held(s) == [12, 1] and s["training_cleared"] == {"1": 1, "7": 1} and s["qb_entrance"] == {"5": 2}
    first = date.fromisoformat(BACK)
    ours = lambda n, back: sorted(TE.open_rows(design, first + timedelta(n), back=back) & {1, 21, 22, 31, 32})
    assert [ours(n, BACK) for n in (0, 1, 15, 16)] == [[21, 31, 32], [21, 22, 31, 32], [21, 22, 31, 32], []]
    assert ours(0, None) == []


def test_coming_back_again_tops_the_tickets_up(design):
    s = state()
    CB.start(design, s, BACK)
    B.take(s, CB.TICKET, 5)
    CB.start(design, s, "2027-02-01")
    assert held(s) == [12, 1] and s[CB.KEY] == {"since": "2027-02-01", "mails": 0}


def test_seven_login_days_bring_seven_mails_and_a_full_mailbox_waits(design):
    s = state()
    assert not CB.bonus(design, s, 0)                                                      # 不是回归的账号
    CB.start(design, s, BACK)
    s["mails"] = [{}] * mail.MAILBOX_CAP
    assert not CB.bonus(design, s, 0) and s[CB.KEY]["mails"] == 0
    s["mails"] = []
    assert [CB.bonus(design, s, 9) for _ in range(9)] == [True] * 7 + [False] * 2
    assert [m["giftbox"] for m in s["mails"]] == list(range(601, 608)) and len({m["uid"] for m in s["mails"]}) == 7
    assert mail.list_item(s["mails"][0], "zh")["10"] == "回歸獎勵"


def test_login_starts_it_and_the_next_days_only_bring_mails(design):
    s, sent = state(), []
    ctx = ctx_of(design, s, sent=sent)
    N.new_day(ctx, BACK, "2026-12-01")
    ctx.commit()
    assert held(s) == [12, 1] and len(s["mails"]) == 1 and len(sent) == 1
    ctx = ctx_of(design, s, "2026-12-31")
    N.new_day(ctx, "2026-12-31", BACK)
    ctx.commit()
    assert held(s) == [12, 1] and len(s["mails"]) == 2 and s[CB.KEY]["since"] == BACK


def test_winning_one_character_stage_uses_the_choice_up(design):
    s, sent = state(), []
    CB.start(design, s, BACK)
    for te, how, left in ((31, BF.LOST, 1), (21, BF.WON, 1), (31, BF.WON, 0)):
        ctx = ctx_of(design, s, sent=sent)
        N.battle_over(ctx, {"source": "training", "te": te}, None, how, None)
        ctx.commit()
        assert held(s) == [12, left]
    assert len(sent) == 1
