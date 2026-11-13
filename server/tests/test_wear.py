"""穿脱装备（S_BACKPACK 33 → 34）和装備回数（不依赖游戏数据，表是假的）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.ids import C_BACKPACK, C_ROLE, S_BACKPACK              # noqa: E402
from server.modules import backpack as N                           # noqa: E402
from server.net.session import login_event                         # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services.equipment import Wear                         # noqa: E402

SWORD, BLUE, RING, MASTER, TICKET, ORE = 410000, 410100, 65162, 420000, 100, 200
TABLES = {
    "item": {SWORD: {"_class": 12, "_enhancedItem": SWORD, "_param1": 500001, "_setting": 14, "_storage_stack": 1},
             BLUE: {"_class": 12, "_enhancedItem": BLUE, "_param1": 500001, "_setting": 14, "_storage_stack": 1},
             RING: {"_class": 4, "_enhancedItem": 65002, "_param1": 600001, "_setting": 14, "_storage_stack": 1},
             MASTER: {"_class": 12, "_enhancedItem": SWORD, "_param1": 500900, "_setting": 14, "_storage_stack": 1},
             TICKET: {"_class": 2, "_setting": 17, "_storage_stack": 999},
             ORE: {"_class": 3, "_setting": 17, "_storage_stack": 999}},
    "equipment": {500001: {"_master": 0}, 600001: {"_master": 0}, 500900: {"_master": 301}},
    "enhanced_item": {SWORD: {"_levelGroup": 1002, "_equippedTimes": 3}, BLUE: {"_levelGroup": 1003, "_equippedTimes": 1},
                      65002: {"_levelGroup": 2002, "_equippedTimes": -1}},
    "role": {201: {"_roleGroup": 201, "_avatarId": 0, "_orbment": 0, "_levelGroup": 0, "_weapon": 500001, "_armor": 400001},
             302: {"_roleGroup": 301, "_avatarId": 0, "_orbment": 0, "_levelGroup": 0, "_weapon": 500101, "_armor": 400101}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def enh(times, mx=3, group=1002):
    return {"enhancement": {"equipped_times": times, "max_equipped_times": mx, "level": {"id": group, "lv": 0, "xp": 0}}}


def bag(*recs):
    """[(键, 物品槽, attr, 数量)] → 背包。"""
    return {k: {"a": n, "slot": slot, "bp": 4, **({"attr": attr} if attr else {})} for k, slot, attr, n in recs}


def test_initial_times_and_attrs_fill_only_what_is_missing():
    w = Wear(Design())
    assert w.initial_times(SWORD) == 3 and w.initial_times(RING) == -1 and w.initial_times(ORE) == -1
    assert w.attrs(SWORD, {}) == enh(3)
    assert w.attrs(SWORD, enh(1)) == enh(1)                                     # 已有的回数不动
    assert w.attrs(RING, None)["enhancement"] == {"equipped_times": -1, "max_equipped_times": -1,
                                                  "level": {"id": 2002, "lv": 0, "xp": 0}}
    assert w.attrs(SWORD, enh(2), times=1) == enh(1) and w.after_recreate(SWORD) == 2 and w.after_wear(-1) == -1


def test_fits_checks_slot_class_and_master():
    w = Wear(Design())
    assert w.fits(SWORD, 1, 201) and not w.fits(SWORD, 2, 201) and w.fits(RING, 4, 201) and not w.fits(ORE, 1, 201)
    assert w.fits(MASTER, 1, 301) and not w.fits(MASTER, 1, 201)


def test_reset_gives_bag_items_full_count_and_worn_ones_one_less():
    items = bag(("410000", 5, enh(-1, -1), 1), ("410000@6", 6, None, 1), ("100", 7, None, 4))
    worn = {"role-local-201": {"1": {"iid": BLUE, "slot": 3, "attr": enh(-1, -1, 1003)}, "4": {"iid": RING, "slot": 4}}}
    assert Wear(Design()).reset(items, worn) == 4
    assert items["410000"]["attr"] == enh(3) and items["410000@6"]["attr"] == enh(3) and "attr" not in items["100"]
    assert worn["role-local-201"]["1"]["attr"] == enh(0, 1, 1003)
    assert worn["role-local-201"]["4"]["attr"]["enhancement"]["equipped_times"] == -1


class Game:
    def __init__(self, items, worn=None, bc=0):
        self.session = {"roles_owned": [201, 302], "items": items, "item_slot_next": 50,
                        "equip_items": worn or {}, "currencies": {"1": bc}}
        self.router, self.events = Router(), Events()
        N.register(self.router)
        N.subscribe(self.events)

    def ctx(self):
        return Ctx(None, self.session, design=Design(), events=self.events, legacy={"role_extra": None})

    def wear(self, eq_type, slot, iid, uid="role-local-201"):
        ctx = self.ctx()
        out = self.router.dispatch(ctx, Rpc.make(S_BACKPACK, u32=[[N.WEAR], [eq_type, 4, slot, iid]], u64=[[9]], strs=[[uid]]))
        replies = [r for r in out if r.index == C_BACKPACK and r.u32[0] == (N.WEAR_REPLY,)]
        assert len(replies) == 1 and replies[0].u64 == ((9,),)
        return replies[0].u32[1][0], out

    @property
    def worn(self):
        return self.session["equip_items"].get("role-local-201", {})


def test_wear_takes_it_from_the_bag_spends_one_count_and_refreshes_the_role():
    g = Game(bag(("410000", 5, enh(3), 1)))
    err, out = g.wear(1, 5, SWORD)
    assert err == N.OK and "410000" not in g.session["items"]
    assert g.worn["1"] == {"iid": SWORD, "slot": 5, "attr": enh(2)}
    role = [r for r in out if r.index == C_ROLE]
    assert role and role[0].u32 == ((561,), (1,))
    data = json.loads(role[0].strs[0][0])["roles_data"]["201"]
    assert data["equipment_item"]["1"]["uid"] == "item-5" and data["equipment_item"]["1"]["attrs"] == enh(2)
    assert [r for r in out if r.index == C_BACKPACK][0].u32[0] == (N.CHANGE,)        # 145 在 34 之前


def test_swap_returns_the_old_one_without_spending_its_count():
    g = Game(bag(("410100", 8, enh(1, 1, 1003), 1)), {"role-local-201": {"1": {"iid": SWORD, "slot": 5, "attr": enh(2)}}})
    assert g.wear(1, 8, BLUE)[0] == N.OK
    assert g.worn["1"]["iid"] == BLUE and g.worn["1"]["attr"] == enh(0, 1, 1003)
    back = [r for k, r in g.session["items"].items() if k.split("@")[0] == "410000"]
    assert len(back) == 1 and back[0]["attr"] == enh(2) and back[0]["slot"] == 50


def test_unwear_puts_it_back_and_empty_unwear_is_ok():
    g = Game({}, {"role-local-201": {"1": {"iid": SWORD, "slot": 5, "attr": enh(0)}}})
    assert g.wear(1, 0, 0)[0] == N.OK and g.worn == {}
    assert g.session["items"]["410000"]["attr"] == enh(0)                           # 脱下不减、不加
    assert g.wear(1, 0, 0)[0] == N.OK


def test_zero_count_costs_a_ticket_first_then_fifty_bc():
    g = Game(bag(("410000", 5, enh(0), 1), ("100", 7, None, 2)), bc=10)
    assert g.wear(1, 5, SWORD)[0] == N.OK and g.session["items"]["100"]["a"] == 1
    assert g.worn["1"]["attr"] == enh(0) and g.session["currencies"]["1"] == 10        # 付了也还是 0
    g = Game(bag(("410000", 5, enh(0), 1)), bc=49)
    assert g.wear(1, 5, SWORD)[0] == N.NO_ENOUGH_CURR and g.worn == {} and "410000" in g.session["items"]
    g = Game(bag(("410000", 5, enh(0), 1)), bc=60)
    assert g.wear(1, 5, SWORD)[0] == N.OK and g.session["currencies"]["1"] == [10, 0]


def test_wrong_requests_change_nothing():
    items = bag(("410000", 5, enh(3), 1), ("420000", 6, enh(3), 1))
    for args, err in (((2, 5, SWORD), N.UNKNOWN), ((1, 9, SWORD), N.EMPTY_SLOT), ((1, 5, BLUE), N.UNKNOW_ITEM),
                      ((1, 6, MASTER), N.UNKNOWN), ((7, 5, SWORD), N.UNKNOWN)):
        g = Game(json.loads(json.dumps(items)))
        assert g.wear(*args)[0] == err and g.worn == {} and g.session["items"] == items
    g = Game(json.loads(json.dumps(items)))
    assert g.wear(1, 6, MASTER, uid="role-local-302")[0] == N.OK                    # 专用装备给对的角色组
    assert Game(items).wear(1, 5, SWORD, uid="role-local-999")[0] == N.UNKNOWN


def test_login_resets_legacy_infinite_counts_once():
    g = Game(bag(("410000", 5, enh(-1, -1), 1)))

    def login():
        ctx = g.ctx()
        login_event(ctx)
        ctx.commit()
    login()
    assert g.session["items"]["410000"]["attr"] == enh(3) and g.session["equip_times_v1"] == 1
    g.session["items"]["410000"]["attr"] = enh(-1, -1)
    login()
    assert g.session["items"]["410000"]["attr"] == enh(-1, -1)                      # 只做一次


def test_failed_wear_does_not_touch_the_save():
    g = Game(bag(("410000", 5, enh(3), 1)), bc=100)
    keys = ("items", "equip_items", "currencies")
    before = json.loads(json.dumps({k: g.session[k] for k in keys}))
    assert g.wear(1, 9, SWORD)[0] == N.EMPTY_SLOT and g.wear(1, 0, 0)[0] == N.OK
    assert {k: g.session[k] for k in keys} == before                                # 空脱也不写个空字典进去
