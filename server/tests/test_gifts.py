"""services/gifts：把一份奖励记到账上并推给客户端。不依赖游戏数据。"""
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.ids import C_BACKPACK, C_ENERGY, C_LEVEL               # noqa: E402
from server.services import currency as CUR                        # noqa: E402
from server.services import gifts                                  # noqa: E402
from server.services import level as LV                            # noqa: E402
from server.services import role_instances as RI                   # noqa: E402
from server.tests.squad import ENERGY, LEVEL                       # noqa: E402

DESIGN = SimpleNamespace(table=lambda name: {"item": {7: {"_class": 3, "_storage_stack": 99}}}.get(name, {}), row=lambda table, rid: None)


def give(monkeypatch, state, got):
    pushed = []
    monkeypatch.setattr(gifts, "push_roles", lambda ctx: pushed.append(list(ctx.state("roles_owned"))))
    ctx = Ctx(None, state, design=DESIGN)
    gifts.give(ctx, got)
    ctx.commit()
    return [m.index for m in ctx.out], pushed


def test_everything_lands_and_is_pushed(monkeypatch):
    state = {"roles_owned": [201]}
    sent, pushed = give(monkeypatch, state, {"currency": {CUR.MIRA: 50}, "items": {7: 3}, "roles": {302: 2, 201: 1}})
    assert state["currencies"][str(CUR.MIRA)][0] == 50 and sent[0] == C_BACKPACK and len(sent) == 2
    assert state["roles_owned"] == [201, 302] and [len(state["role_dupes"][r]) for r in ("201", "302")] == [1, 1] and pushed == [[201, 302]]


def test_equipment_comes_with_how_often_it_can_be_worn(monkeypatch):
    tables = {"item": {9: {"_class": 4, "_enhancedItem": 5}}, "enhanced_item": {5: {"_equippedTimes": 3, "_levelGroup": 8}}}
    monkeypatch.setattr(DESIGN, "table", lambda name: tables.get(name, {}))
    state = {}
    give(monkeypatch, state, {"items": {9: 2}})
    assert [rec["attr"]["enhancement"] for rec in state["items"].values()] == [{"equipped_times": 3, "max_equipped_times": 3, "level": {"id": 8, "lv": 0, "xp": 0}}] * 2


def test_nothing_to_give_sends_nothing(monkeypatch):
    assert give(monkeypatch, {"roles_owned": [201]}, {}) == ([], [])


def test_a_full_roster_is_told_once(monkeypatch):
    state = {"roles_owned": list(range(1, 51))}
    sent, _ = give(monkeypatch, state, {"roles": {302: 1, 303: 1}})
    assert len(state["roles_owned"]) == 50 and sent == [RI.full_message()[0]]


def test_parts_are_added_up():
    assert gifts.merged({"items": {7: 1}}, None, {"items": {7: 2}, "roles": {302: 1}}) == {"currency": {}, "items": {7: 3}, "roles": {302: 1}}


def test_squad_exp_can_wait_with_its_banner_until_the_battle_is_over():
    tables = {**LEVEL, "energy": ENERGY}
    design = SimpleNamespace(table=lambda name: tables.get(name, {}), row=lambda name, rid: tables.get(name, {}).get(rid))
    clock = FixedClock(datetime(2026, 12, 26, tzinfo=timezone.utc))

    def run(fn, *args):
        ctx = Ctx(clock, state, design=design)
        fn(ctx, *args)
        ctx.commit()
        return [m.index for m in ctx.out]
    state = {}
    assert run(LV.push, 0) == [] and run(LV.push, 199) == [C_LEVEL]
    assert run(LV.push, 301, True) == [C_ENERGY] and state["player_lv"] == 3           # 升级送的 AP 先推，等级等着
    assert run(LV.release) == [C_LEVEL] and run(LV.release) == []
