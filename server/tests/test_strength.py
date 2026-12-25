"""队员的能力值和总战力（services/strength）。不依赖游戏数据，表是假的。"""
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.services import strength as ST                         # noqa: E402

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
DESIGN = SimpleNamespace(row=lambda name, rid: {"_id": rid} if rid != 5 else None)


@pytest.fixture(autouse=True)
def parts(monkeypatch):
    """能力值 = 角色号；HP 之外都是 0，速度 200：战力分 = 角色号 × 4。"""
    for name in ("RoleData", "Crafts"):
        monkeypatch.setattr(ST, name, lambda design: None)
    monkeypatch.setattr(ST, "craft_data", lambda design, s: {"80201": {"crafts": [7]}})
    monkeypatch.setattr(ST.BS, "kits", lambda design, builder, s, members, crafts, book: [{"role": {"id": rid, "uid": uid}, "plate": None, "book": book} for rid, uid in members])
    monkeypatch.setattr(ST.BS, "role_data", lambda kit: {**kit["role"], **kit["book"]["80201"]})
    monkeypatch.setattr(ST, "Heroes", lambda design: SimpleNamespace(sheet=lambda role, plate: SimpleNamespace(attrs={2: role["id"] + 0.9, 6: 0, 7: 0, 8: 0, 9: 0, 10: 200})))


def test_unknown_roles_are_skipped():
    assert ST.roles(DESIGN, {}, [(80219, "a"), (5, "b")]) == [{"id": 80219, "uid": "a", "crafts": [7]}]
    assert ST.attrs(DESIGN, {}, "b", 5) is None and ST.attrs(DESIGN, {}, "a", 11) == {"hp": 11, "str": 0, "def": 0, "ats": 0, "adf": 0, "spd": 200}


def test_the_strongest_counts_in_full_and_the_rest_a_tenth(monkeypatch):
    monkeypatch.setattr(ST.TM, "members", lambda s: ([(100, "a"), (300, "b"), (5, "c")], [(900, "d")]))
    assert ST.total(DESIGN, {}) == 1200 + 40
    monkeypatch.setattr(ST.TM, "members", lambda s: ([], []))
    assert ST.total(DESIGN, {}) == 0


def test_the_recent_total_is_kept_for_a_minute_and_all_through_a_battle(monkeypatch):
    powers, s = iter((1, 2, 3)), {}
    monkeypatch.setattr(ST, "total", lambda design, s: next(powers))

    def ask(seconds):
        ctx = Ctx(FixedClock(NOW + timedelta(seconds=seconds)), s)
        value = ST.recent(ctx)
        ctx.commit()
        return value
    assert [ask(0), ask(60), ask(61)] == [1, 1, 2]
    s["in_battle"] = True
    assert ask(1000) == 2
    s["in_battle"] = False
    assert ask(1000) == 3
