"""飞行船（services/airship 和 modules/airship）：升级、舱位、舱室、使用时限、船员、加成、生产、加速，应答形状。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import random
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_AIRSHIP, C_BACKPACK, C_ROLE, S_AIRSHIP    # noqa: E402
from server.modules import airship as N                            # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import airship as A                           # noqa: E402
from server.services import airship_session as AX                  # noqa: E402
from server.services import bag as B                               # noqa: E402
from server.services import currency as CUR                        # noqa: E402
from server.services.role_instances import capacity                # noqa: E402
from server.services.role_manage import Failed, expand             # noqa: E402
from server.tests.counting import Counted  # noqa: E402

T0 = 1_800_000_000
WOOD, DISH = 500, 501
AMY, BEN = "role-local-11", "role-local-12"


def cost(cid, curr=(), items=()):
    pad = lambda part, i: ([x[i] for x in part] + [0] * 8)[:8]
    return {"_id": cid, "_currType": pad(curr, 0), "_currAmount": pad(curr, 1), "_itemId": pad(items, 0), "_itemAmount": pad(items, 1)}


def cabin(cid, origin, rank=0, bonus=(), **kw):
    """bonus：[(类型, crewmod, v1, v2, 上限)]。"""
    slots = (list(bonus) + [(0, 0, 0, 0, 0)] * 5)[:5]
    row = {"_id": cid, "_origin_id": origin, "_cabin_rank": rank, "_cabin_size": 1, "_cabin_type": 3, "_have_limit": 1, "_people_limit": 2, "_upgrade_price": 0,
           "_upgrade_cabin_id": 0, "_implement_group": 1, "_buy_level_cap": 1, "_buy_shiprank_cap": 0, "_buy_price": 0, "_sale_price": 5, "_add_time_min": 0,
           "_produce_recipe": 0, "_addition_type": [b[0] for b in slots], "_addition_modifire": [b[1] for b in slots], "_addition_v1": [b[2] for b in slots],
           "_addition_v2": [b[3] for b in slots], "_addition_v3": [0] * 5, "_addition_limit": [b[4] for b in slots]}
    return {**row, **kw}


def recipe(rid, group, kind=1, out=((DISH, 100, 1),), **kw):
    pad = lambda i: ([o[i] for o in out] + [0] * 4)[:4]
    return {**{"_id": rid, "_recipe_group": group, "_recipe_type": kind, "_recipe_id": pad(0), "_recipe_rate": pad(1), "_stack": pad(2), "_recipe_stack_max": 5,
               "_recipe_price": 0, "_recipe_time": 60, "_recipe_ap": 0, "_recipe_bc": 30}, **kw}


def mod(mid, para, alt, kind=1, j=0, para2=0, alt2=0.0):
    at = lambda x, zero=0: [x if i == j else zero for i in range(3)]
    return {"_id": mid, "_enable_mod": at(True, False), "_crewModifier": at(kind), "_para1": at(para), "_alt1": at(alt, 0.0), "_para2": at(para2), "_alt2": at(alt2, 0.0)}


def tech(tid, kind, rank=0, meth=1, n=1, group=0):
    return {"_id": tid, "_techRank": rank, "_techPrice": 2, "_techAdditionType": kind, "_techMeth": [meth, 0, 0], "_techMod": [n, 0, 0], "_techRecipe": group}


def by_id(*rows):
    return {r["_id"]: r for r in rows}


KITCHEN, EX, HALL, MONEY = 310, 160, 820, 210
TABLES = {
    "airship_upgrade": by_id(*({"_id": r + 1, "_shipRank": r, "_shipModel": 1 + r // 2, "_upgradePrice": 60001 + r if r < 3 else 0, "_crewCount": r, "_storageCount": 2 * r,
                                "_conserveCount": 0, "_backpackCount": 1, "_moraleCount": 0} for r in range(4))),
    "upgrade": by_id(*({"_id": 60001 + r, "_condition1": 3, "_param1": 5, "_condition2": 2 if r else 0, "_param2": 252 if r else 0, "_cost": 1} for r in range(3))),
    "cost": by_id(cost(1, [(16, 100)], [(WOOD, 2)]), cost(2, [(16, 10)]), cost(3, [(1, 100)]), cost(4, items=[(WOOD, 3)]), cost(5, [(16, 7)])),
    "cabin_unlock": by_id(*({"_id": n, "_unlockConut": n, "_playerLevel": 1, "_shipRank": 0, "_unlockPrice": 2} for n in range(1, 10))),
    "cabin": by_id(
        cabin(KITCHEN, KITCHEN, _buy_price=2, _produce_recipe=51, _upgrade_price=2, _upgrade_cabin_id=311, _have_limit=2, bonus=[(12, 1, 60, 0, 62), (7, 0, 0, 0, 3)]),
        cabin(311, KITCHEN, 1, _produce_recipe=52, bonus=[(12, 1, 60, 0, 62), (7, 0, 0, 0, 3), (13, 0, 25, 0, 50)]),
        cabin(EX, EX, _buy_price=3, _add_time_min=1440, bonus=[(1, 2, 1, 0, 3), (14, 3, 60002, 4, 10), (21, 0, 9, 9, 9), (8, 0, 5, 5, 9)]),
        cabin(HALL, HALL, _buy_price=2, _cabin_size=2), cabin(MONEY, MONEY, _buy_price=2, _produce_recipe=70), cabin(230, 230)),
    "cabin_technology": by_id(tech(1, 7), tech(2, 12, group=80), tech(3, 7, rank=1)),
    "cabin_technology_group": {1: {"_id": 1, "_techID1": 1, "_techID2": 2, "_techID3": 3}},
    "cabin_recipe": by_id(recipe(100, 51, _recipe_price=4), recipe(101, 52), recipe(102, 61), recipe(103, 80, _recipe_bc=0), recipe(104, 99),
                          recipe(105, 70, 12, ((16, 50, 1000), (16, 50, 2000)))),
    "crewmod": by_id(mod(1, 16, 100.0), mod(2, 1, 4.0), mod(3, 6, 8.0, j=1)),
    "role": {i: {"_id": i, "_nonRegular": i == 14} for i in (11, 12, 13, 14)},
    "item": {i: {"_id": i, "_class": 2, "_setting": 14, "_storage_stack": 99} for i in (WOOD, DISH)},
    "item_setting": {14: {"_backpack_group": 0}},
}
CREW = {AMY: {1: 6, 6: 20, 16: 150}, BEN: {1: 6, 6: 20, 16: 90}}


class Design:
    def __init__(self, tables=TABLES):
        self.tables = tables

    def table(self, name):
        return self.tables[name]

    def row(self, name, rid):
        return self.tables[name].get(rid)


def save(**kw):
    s = {"currencies": {"1": [1000, 0], "16": [10000, 0]}, "items": {}, "item_slot_next": 1, "player_lv": 60, "roles_owned": [11, 12, 13, 14], "quests": {"252": {"status": 4}},
         "airship": {**A.new(), "unlocked": [1, 2, 3, 11]}}
    B.grant(s, B.Rules(Design()), WOOD, 50, False)
    return {**s, **kw}


def ship(s, now=T0, seed=1):
    return A.Ship(Design(), s, lambda uid: CREW.get(uid, {}), now, random.Random(seed))


def furnished(*uids):
    s = save()
    h = ship(s)
    h.buy(1, KITCHEN)
    h.set_crew(1, uids or [AMY])
    return s


def refused(fn, *args):
    with pytest.raises(A.Refused):
        fn(*args)


def test_ship_upgrade_checks_level_and_quest_and_pays_together():
    s = save(player_lv=4)
    refused(ship(s).upgrade_ship)
    s.update(player_lv=5, quests={})
    h = ship(s)
    h.upgrade_ship()                                               # 第一级没有任务条件
    assert h.st["rank"] == 1 and CUR.get(s, 16) == 9900 and B.count(s, WOOD) == 48
    refused(h.upgrade_ship)
    s["quests"] = {"252": {"status": 4}}
    B.take(s, WOOD, 47)
    refused(ship(s).upgrade_ship)                                  # 材料不够，钱也不扣
    assert CUR.get(s, 16) == 9900
    h.st["rank"] = 3
    refused(h.upgrade_ship)                                        # 到顶


def test_gates_follow_the_ship_model_and_the_size():
    s = save(airship=A.new())
    h = ship(s)
    h.unlock(4)
    refused(h.unlock, 4)
    refused(h.unlock, 10)                                          # 船型 1 只有 9 个
    h.st["rank"] = 2
    h.unlock(11)
    refused(h.buy, 4, HALL)
    refused(h.buy, 11, KITCHEN)
    refused(h.buy, 5, KITCHEN)                                     # 没开放
    h.buy(11, HALL)
    h.buy(4, KITCHEN)
    refused(h.buy, 4, KITCHEN)                                     # 占着


def test_shop_sells_only_first_rank_with_a_price_up_to_the_limit():
    h = ship(save())
    for cid in (311, 230, 999):
        refused(h.buy, 1, cid)
    h.buy(1, KITCHEN)
    h.to_storage(1)
    h.buy(1, KITCHEN)
    refused(h.buy, 2, KITCHEN)                                     # 仓库里的也算


def test_time_limited_cabin():
    s = save()
    h = ship(s)
    h.buy(1, EX)
    h.buy(2, MONEY)
    cab = h.cabin(1)
    assert h.left(cab) == 86400 and h.cabin_json(cab)["remaining_time_sec"] == 86400 and h.cabin_json(h.cabin(2))["remaining_time_sec"] == 0
    h.add_time(1)
    assert h.left(cab) == 2 * 86400 and CUR.get(s, 1) == 800
    refused(h.add_time, 2)                                         # 没有时限
    s["airship"] = h.st
    late = ship(s, T0 + 5 * 86400)
    assert not late.alive(late.cabin(1)) and late.alive(late.cabin(2))
    late.add_time(1)                                               # 到期了从现在起算
    assert late.left(late.cabin(1)) == 86400
    late.cabin(1)["expires"] = T0 + 5 * 86400 + A.MAX_LIFE
    refused(late.add_time, 1)


def test_expired_cabin_does_not_start_production():
    s = furnished()
    h = ship(s)
    h.design = Design({**TABLES, "cabin": {**TABLES["cabin"], KITCHEN: {**TABLES["cabin"][KITCHEN], "_add_time_min": 60}}})
    refused(h.produce, 1, 1, 100, 1)
    refused(h.quick, 1, 1, 100, 1)


def test_storage_keeps_level_and_equipment_and_sells():
    s = furnished()
    h = ship(s)
    h.upgrade_cabin(1)
    h.unlock_tech(1, 1)
    refused(h.upgrade_cabin, 1)
    assert h.to_storage(1) == (1, [AMY])
    cab = h.st["storage"]["1"]
    assert (cab["cabin_id"], cab["level"], cab["tech"], cab["crew"]) == (311, 1, [1], [])
    h.to_ship(1, 2)
    assert h.cabin(2)["slot_id"] == 2 and not h.st["storage"]
    refused(h.sell, 1)                                             # 船上的不能卖
    h.to_storage(2)
    had = CUR.get(s, 16)
    h.sell(1)
    assert CUR.get(s, 16) == had + 7 and not h.st["storage"]


def test_equipment_needs_the_group_and_the_cabin_rank():
    h = ship(furnished())
    refused(h.unlock_tech, 1, 3)
    refused(h.unlock_tech, 1, 9)
    h.unlock_tech(1, 1)
    refused(h.unlock_tech, 1, 1)
    assert h.lines(h.cabin(1)) == 2


def test_crew_must_be_free_and_moves_between_cabins():
    s = furnished(AMY, BEN)
    s.update(deploy=[13], deploy_uids=["role-local-13"])
    h = ship(s)
    h.buy(2, MONEY)
    h.produce(1, 1, 100, 1)
    assert A.behaviors(s) == {AMY: A.PRODUCING, BEN: A.PRODUCING, "role-local-13": 2}
    refused(h.set_crew, 2, ["role-local-13"])                      # 在编成里
    refused(h.set_crew, 2, ["nobody"])
    refused(h.set_crew, 2, ["role-local-14"])                      # 素材用的角色
    refused(h.set_crew, 2, [AMY, BEN, "role-local-13"])
    assert h.set_crew(2, [AMY]) == ([AMY, BEN], [1])               # 原来那舱的生产中止，剩下的人也变了
    assert h.cabin(1)["crew"] == [BEN] and not h.cabin(1)["produce_line"] and A.behaviors(s)[BEN] == A.IDLE
    h.st["expeditions"] = {"2": {"members": [AMY]}}
    assert A.behaviors(s)[AMY] == A.EXPEDITION and A.away(s) == {AMY}
    for call in ((h.set_crew, 1, [AMY]), (h.set_crew, 2, []), (h.clear_crew, 2), (h.to_storage, 2), (h.produce, 2, 1, 105, 1)):
        refused(*call)
    s["conquering"] = {"teams": {"1": [BEN]}}
    refused(h.set_crew, 1, [BEN])                                  # 試練の道的编成


def test_bonus_truncates_after_adding_everything():
    s = furnished()
    h = ship(s)
    h.buy(2, EX)
    ex = h.cabin(2)
    ex["crew"] = [AMY, BEN]
    assert dict(h.bonuses(ex)) == {1: 3, 14: 9, 8: 0}              # 1 + 6/4 + 6/4 = 4 → 上限 3；4 + 20/8 × 2 = 9；类型 21 不认识，不出现
    ex["crew"] = [AMY]
    assert h.bonus(ex, 1) == 2                                     # 1 + 1.5 取整
    assert h.limits() == {"1": 1, "2": 0, "6": 0, "crew": 2}
    ex["tech"] = [1]
    assert h.total(7) == 0                                         # 这个舱室没有生产线加成，设备不起作用


def test_recipes_come_from_rank_equipment_and_crew():
    s = furnished()
    h = ship(s)
    assert h.recipes(h.cabin(1)) == {51, 61}                       # 60 + 150 / 100
    refused(h.produce, 1, 1, 101, 1)
    refused(h.produce, 1, 1, 104, 1)
    h.unlock_tech(1, 2)
    h.upgrade_cabin(1)
    assert h.recipes(h.cabin(1)) == {51, 52, 62, 80}                   # 设备也给「研究中」加 1
    assert h.produce(1, 1, 101, 2) == 2 * 3600 * 75 // 100         # 25% 短缩
    job = h.cabin(1)["produce_line"]["1"]
    assert job["total"] == 7200 and h.haste_price(job) == 45       # 客户端按没缩短的时间折算：60 BC × 5400 / 7200
    refused(h.produce, 1, 1, 100, 1)                               # 线在用
    refused(h.produce, 1, 2, 100, 1)                               # 没有第 2 条
    refused(h.quick, 1, 1, 100, 6)                                 # 超过一次的批数


def test_production_pays_material_and_harvests_when_done():
    s = furnished()
    h = ship(s)
    h.produce(1, 1, 100, 2)
    s["airship"] = h.st
    assert B.count(s, WOOD) == 44 and h.line_left(1, 1) == 7200
    refused(ship(s, T0 + 7190).harvest, 1, 1)
    done = ship(s, T0 + 7198)                                      # 客户端可能快几秒
    assert done.line_left(1, 1) == 0
    assert done.harvest(1, 1) == [(0, DISH, 1), (0, DISH, 1)]
    assert B.count(s, DISH) == 2 and done.counts == {"cabin_make": 1, "cooking": 1, "dish": 2, "element_stone": 0} and done.changes
    refused(done.harvest, 1, 1)
    refused(done.harvest_all)


def test_full_bag_keeps_the_product():
    s = furnished()
    h = ship(s)
    h.buy(2, MONEY)
    h.set_crew(2, [BEN])
    h.produce(1, 1, 100, 1)
    h.produce(2, 1, 105, 3)
    s["airship"], s["backpack_buys"] = h.st, {}
    s["items"].update({"x%d" % i: {"slot": 100 + i, "bp": 3, "amount": 1} for i in range(200)})
    late = ship(s, T0 + 9 * 3600)
    refused(late.harvest, 1, 1)
    had = CUR.get(s, 16)
    got = late.harvest_all()                                       # 出钱的那条照收
    assert {(slot, line) for slot, line, _, _ in got} == {(2, 1)} and len(got) == 3 and late.cabin(1)["produce_line"]
    assert CUR.get(s, 16) - had == late.counts["airship_income"] == sum((1000, 2000)[i] for *_, i in got)


def test_haste_costs_bc_by_the_time_left():
    s = furnished()
    h = ship(s)
    h.produce(1, 1, 100, 2)                                        # 60 BC / 7200 秒
    job = h.cabin(1)["produce_line"]["1"]
    for left, price in ((7200, 60), (5000, 42), (60, 1), (59, 1), (10, 1), (0, 0)):         # 60 秒 = 0.5，四舍五入
        h.now = T0 + 7200 - left
        assert h.haste_price(job) == price, left
    h.now = T0
    s["currencies"]["1"] = [59, 0]
    refused(h.haste, 1, 1)
    s["currencies"]["1"] = [61, 0]
    assert h.haste(1, 1) == [(0, DISH, 1)] * 2                     # 做完直接收取
    assert CUR.get(s, 1) == 1 and not h.cabin(1)["produce_line"]
    refused(h.quick, 1, 1, 100, 1)
    s["currencies"]["1"] = [30, 0]
    assert h.quick(1, 1, 100, 1) == [(0, DISH, 1)] and CUR.get(s, 1) == 0


def test_recipe_without_a_bc_price_cannot_be_hastened():
    s = furnished()
    h = ship(s)
    h.unlock_tech(1, 2)
    h.produce(1, 1, 103, 1)
    refused(h.haste, 1, 1)
    refused(h.quick, 1, 1, 103, 1)


def test_cancel_gives_nothing_back():
    s = furnished()
    h = ship(s)
    h.produce(1, 1, 100, 1)
    h.cancel(1, 1)
    assert B.count(s, WOOD) == 47 and not h.cabin(1)["produce_line"]
    refused(h.cancel, 1, 1)


def test_capacity_counts_the_ship():
    s = {"ship_bonus": {"1": 3, "2": 8, "6": 7, "crew": 8}, "currencies": {"1": [9000, 0]}, "roles_owned": []}
    assert B.capacity(s, 1) == 23 and B.capacity(s, 2) == 158 and capacity(s) == 58
    assert json.loads(B.info_json(s))[5][0] == 17
    s["role_max_extra"] = 945
    assert expand(s)["capacity"] == 1008                           # 飞行船给的不占扩充的次数
    with pytest.raises(Failed):
        expand(s)


# ---- 路由 ----
def call(s, cmd, *args, strs=(), at=T0):
    clock, counts = FixedClock(datetime.fromtimestamp(at, timezone.utc)), Counted()
    ctx = Ctx(clock=clock, session=s, design=Design(), events=counts)
    router = Router()
    N.register(router)
    router.dispatch(ctx, Rpc.make(S_AIRSHIP, [[N.M.up[cmd]], list(args)], (), (), [list(strs)]))
    ctx.commit()
    return ctx.out, counts


def replies(out, index=C_AIRSHIP):
    return [([list(x) for x in o.u32], [list(x) for x in o.strs]) for o in out if o.index == index]


@pytest.fixture(autouse=True)
def crew(monkeypatch):
    monkeypatch.setattr(AX, "crew_of", lambda design, session: lambda uid: CREW.get(uid, {}))
    monkeypatch.setattr(AX, "push", lambda ctx, **kw: ctx.send(C_ROLE, u32=[[257]], strs=[["{}"]]))


def test_replies():
    s = save()
    out, _ = call(s, "BuyCabin", 1, KITCHEN)
    ((head, text),) = replies(out)
    assert head == [[3], [1, 1]] and json.loads(text[0][0])["cabin_id"] == KITCHEN
    out, _ = call(s, "AddMultipleCrew", 1, strs=[AMY])
    assert replies(out) == [([[36], [1, 1]], [[AMY]])]
    assert replies(out, C_ROLE) == [([[564], [11]], [['{"id":11,"is_real":true}']])]
    s.update(deploy=[13], deploy_uids=["role-local-13"])
    out, _ = call(s, "AddMultipleCrew", 1, strs=["role-local-13"])
    assert replies(out) == [([[36], [0, 1]], [[]])]                # 编成里的
    out, _ = call(s, "StartProduce", 1, 1, 51, 100, 2)
    assert replies(out)[0][0] == [[20], [1, 1, 1, 100, 7200, 2]] and replies(out, C_ROLE)[0][1] == [['{"id":12,"is_real":true}']]
    assert replies(call(s, "CheckProductDone", 1, 1, at=T0 + 60)[0])[0][0] == [[23], [0, 1, 1, 7140]]
    out, _ = call(s, "Sync", at=T0 + 60)
    data = json.loads(replies(out)[0][1][0][0])
    assert replies(out)[0][0] == [[1], [1, 0]] and data["cabin_list"]["1"]["produce_line"] == {"1": [100, 7200, 7140, 2]} and data["unlock_list"]["11"] is True
    out, counts = call(s, "SkipProduct", 1, 1)
    assert [head for head, _ in replies(out)] == [[[22], [1]], [[21], [1, 1, 1]]] and counts == [{"cabin_make": 1, "cooking": 1, "dish": 2}]
    assert json.loads(replies(out)[1][1][0][0]) == {"production_list": [DISH, DISH], "indexs": [0, 0]}
    call(s, "StartProduce", 1, 1, 51, 100, 2)
    out, counts = call(s, "HarvestAllProduct", at=T0 + 7200)
    assert json.loads(replies(out)[0][1][0][0]) == {"all_product": [[1, 1, DISH, 0]] * 2} and counts == [{"cabin_make": 1, "cooking": 1, "dish": 2}]
    assert replies(call(s, "MoveCabinToStorage", 1)[0])[0][0] == [[5], [1, 1, 1]]


def test_quick_production_pays_and_delivers():
    s = furnished()
    wood, bc = B.count(s, WOOD, ()), s["currencies"]["1"][0]
    out, counts = call(s, "QuickProduce", 1, 1, 100, 1)
    assert replies(out)[0][0] == [[32], [1, 100]] and counts
    assert B.count(s, WOOD, ()) < wood and s["currencies"]["1"][0] == bc - 30 and B.count(s, DISH, ()) == 1
    assert [o for o in out if o.index == C_BACKPACK]


def test_every_command_answers_even_when_refused():
    for cmd in N.M.up:
        out, _ = call(save(), cmd)
        assert len(replies(out)) == 1, cmd
    s = save()
    before = copy.deepcopy(s["currencies"])
    assert replies(call(s, "AddCabinTime", 1)[0])[0][0] == [[38], [0, 1, 0]]
    assert replies(call(s, "QuickProduce", 1, 1, 100, 1)[0])[0][0] == [[32], [0, 1, 1, 100, 1]] and s["currencies"] == before


def test_capacity_is_pushed_when_the_ship_changes_it():
    s = save()
    out, _ = call(s, "UpgradeShip")
    assert s["ship_bonus"] == {"1": 1, "2": 2, "6": 0, "crew": 1} and len([o for o in out if o.index == C_BACKPACK]) == 1
    assert replies(out, C_ROLE)[0][0] == [[257]]                   # 角色栏上限只随角色同步下发
    out, _ = call(s, "UnlockCabin", 4)
    assert not [o for o in out if o.index == C_BACKPACK]           # 上限没变、背包也没动
    s["ship_bonus"] = {}
    ctx = Ctx(clock=FixedClock(datetime.fromtimestamp(T0, timezone.utc)), session=s, design=Design())
    N.refresh(ctx)                                                 # 登录时重算
    ctx.commit()
    assert s["ship_bonus"]["2"] == 2


def test_battle_bonus():
    s = save()
    assert AX.battle_bonus(Design(), {}) == (0, 0)
    call(s, "BuyCabin", 1, EX)
    call(s, "AddMultipleCrew", 1, strs=[AMY])
    assert AX.battle_bonus(Design(), s) == (6, 0)                  # 4 + 20 / 8
