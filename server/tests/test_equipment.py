"""装备养成规则：熟練度訓練（一次升 N 级、+9 升阶、稀有度门槛、成本累加）。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.ids import C_BACKPACK, C_CURRENCY, C_ROLE, S_BACKPACK   # noqa: E402
from server.modules import equipment as N                          # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import currency as CUR                        # noqa: E402
from server.services import equipment as E                         # noqa: E402

W1, W2 = 400001, 400002


class Design:
    def table(self, name):
        return {
            "role": {201: {"_weapon": W1, "_armor": 500001, "_rarity": 1}, 202: {"_weapon": W1, "_rarity": 2}},
            "equipment": {W1: {"_equipUpgrade": 1000, "_nextEquipId": W2},
                          W2: {"_equipUpgrade": 2000, "_nextEquipId": 0, "_upgradeRarityRequirement": 2},
                          500001: {"_equipUpgrade": 0}},
            "upgrade": {**{1000 + i: {"_cost": 1000 + i} for i in range(10)}, **{2000 + i: {"_cost": 2000 + i} for i in range(10)}},
            "cost": {**{1000 + i: {"_currType": [16, 36], "_currAmount": [100 + i, 10], "_itemId": [3001], "_itemAmount": [1]}
                        for i in range(10)},
                     **{2000 + i: {"_currType": [16], "_currAmount": [1], "_itemId": [], "_itemAmount": []} for i in range(10)}},
        }[name]


P = E.Proficiency(Design())


def test_levels_and_costs_add_up():
    err, curr, items, eqid, lv = P.plan({}, 201, E.WEAPON, 3)
    assert (err, eqid, lv) == (E.OK, W1, 3)
    assert curr == {16: 100 + 101 + 102, 36: 30} and items == {3001: 3}


def test_rank_up_after_plus9_needs_rarity():
    s = {"equip_lv": {"201": [9, 0]}}
    assert P.plan(s, 201, E.WEAPON, 1)[0] == E.RARITY                  # ★1 不能升到要求 ★2 的下一阶
    s = {"equip_lv": {"202": [9, 0]}}
    err, curr, _, eqid, lv = P.plan(s, 202, E.WEAPON, 2)               # 升阶（第 9 行成本）后再 +1
    assert (err, eqid, lv) == (E.OK, W2, 1) and curr == {16: 109 + 1, 36: 10}


def test_max_rank_and_no_upgrade_chain():
    s = {"equip_ovr": {"202": [W2, 0]}, "equip_lv": {"202": [9, 0]}}
    assert P.plan(s, 202, E.WEAPON, 1)[0] == E.MAX_RANK               # 最后一阶 +9
    assert P.plan({}, 201, E.ARMOR, 1)[0] == E.MAX_RANK               # 没有熟練度链的装备
    assert P.plan({}, 201, E.WEAPON, 0)[0] == E.FAIL


def test_dirty_override_falls_back_to_base():
    s = {"equip_ovr": {"201": [410000, 0]}, "equip_lv": {"201": [0, 0]}}         # 旧版穿装写进去的物品 id
    assert P.current(s, 201, E.WEAPON) == (W1, 0)


# ---- 装備強化 ----
T, M, M2, JUNK, T2 = 410000, 400000, 400001, 900, 420000
ENH_TABLES = {
    "item": {T: {"_enhancedItem": T, "_class": 12}, M: {"_enhancedItem": M, "_class": 12},
             M2: {"_enhancedItem": M, "_class": 12}, JUNK: {"_enhancedItem": 0}, T2: {"_enhancedItem": T, "_class": 12},
             96: {"_class": 3, "_storage_stack": 999}},
    "item_setting": {},
    "enhanced_item": {T: {"_group": 111, "_levelGroup": 1001, "_upgradePrice": 200011, "_expGroup": 101, "_nextItem": 0,
                          "_syntheticRequirement": [101, 101, 0], "_syntheticPrice": 205010, "_syntheticBox": 300},
                      M: {"_group": 101, "_levelGroup": 1001, "_upgradePrice": 200011, "_expGroup": 0, "_nextItem": 0}},
    "giftbox": {},
    "itemdrop": {300: {"_type": [4], "_item": [301], "_amount": [1]}, 301: {"_type": [2], "_item": [T2], "_amount": [1]}},
    "level": {1001: {"_lvMin": 0, "_lvMax": 3, "_ivalIdStart": 10001, "_ivalIdEnd": 10004}},
    "level_ival": {10001: {"_xpCap": 100, "_lvAutoUpdate": True}, 10002: {"_xpCap": 200, "_lvAutoUpdate": True},
                   10003: {"_xpCap": 300, "_lvAutoUpdate": True}, 10004: {"_xpCap": 999999, "_lvAutoUpdate": True}},
    "item_exp": {1: {"_group": 0, "_lv": 0, "_exp": 150}, 2: {"_group": 0, "_lv": 1, "_exp": 3},
                 3: {"_group": 0, "_lv": 2, "_exp": 100000}, 4: {"_group": 0, "_lv": 3, "_exp": 100}},
    "equipment": {},
    "cost": {200011: {"_currType": [16], "_currAmount": [1000], "_itemId": [75201], "_itemAmount": [3]},
             200012: {"_currType": [16], "_currAmount": [2000], "_itemId": [], "_itemAmount": []},
             200013: {"_currType": [16], "_currAmount": [3000], "_itemId": [], "_itemAmount": []},
             205010: {"_currType": [16], "_currAmount": [6000], "_itemId": [75101], "_itemAmount": [100]}},
}


class EnhDesign:
    def table(self, name):
        return ENH_TABLES[name]

    def row(self, name, i):
        return {"_class": 12, "_rarity": 1, **ENH_TABLES[name][i]}


X = E.Enhance(EnhDesign())


def test_enhance_cost_per_level_touched():
    # lv0 xp0 吃 150：lv0 整级（占比 1）+ lv1 的 50/200（0.25）
    assert X.plan(T, 0, 0, [(M, 0)]) == (E.OK, {16: 1000 + 500}, {75201: 3}, 1, 50)


def test_enhance_cost_rounds_up_and_at_least_one():
    # 同一级里吃 3：占比 0.03 → ミラ 30，素材 0.09 → 记 1
    assert X.plan(T, 0, 10, [(M, 1)]) == (E.OK, {16: 30}, {75201: 1}, 0, 13)
    # 占比 round(100/300, 4) = 0.3333 → 3000 × 0.3333 = 999.9 → 1000
    assert X.plan(T, 2, 0, [(M2, 3)]) == (E.OK, {16: 1000}, {}, 2, 100)
    assert X._new_lv(3, {0: 100, 1: 200, 2: 300, 3: 0}, {i: True for i in range(4)}, 2, 200, 100) == (3, 0)


def test_enhance_max_level_and_waste():
    err, curr, _, lv, xp = X.plan(T, 0, 0, [(M, 2)])                         # 经验远超满级：升到 lvMax，多的作废
    assert (err, lv, xp) == (E.OK, 3, 0) and curr == {16: 1000 + 2000 + 3000}
    assert X.plan(T, 3, 0, [(M, 0)])[0] == E.MAX_RANK


def test_enhance_rejects_bad_input():
    assert X.plan(T, 0, 0, [])[0] == E.FAIL                                   # 没有素材
    assert X.plan(T, 0, 0, [(JUNK, 0)])[0] == E.FAIL                          # 不能当素材的
    assert X.plan(T, 0, 0, [(M, 7)])[0] == E.FAIL                             # 经验表没有这一级
    assert X.plan(JUNK, 0, 0, [(M, 0)])[0] == E.FAIL                          # 目标不能强化


# ---- 装備錬成 ----
R = E.Recreate(EnhDesign(), __import__("server.services.rewards", fromlist=["Rewards"]).Rewards(
    ENH_TABLES["giftbox"], ENH_TABLES["itemdrop"]))


def test_recreate_needs_max_level_and_exact_materials():
    assert R.plan(T, 3, [M, M2], False) == (E.OK, {16: 6000}, {75101: 100}, T2)     # 嵌套池抽到 T2
    assert R.plan(T, 3, [M, M2], True)[2] == {75101: 100, 96: 1}                     # 保留属性另扣 1 个安定剤
    assert R.plan(T, 2, [M, M2], False)[0] == E.FAIL                                # 没满级
    assert R.plan(T, 3, [M], False)[0] == E.FAIL                                    # 少一个
    assert R.plan(T, 3, [M, M2, M], False)[0] == E.FAIL                             # 多一个
    assert R.plan(T, 3, [M, T2], False)[0] == E.FAIL                                # 混进别组
    assert R.plan(M, 3, [T, T2], False)[0] == E.FAIL                                # 没有錬成池的装备


# ---- 请求 ----
ROLE_ROWS = {rid: {"_id": rid, "_weapon": W1, "_armor": 500001, "_rarity": 2, "_roleGroup": rid, "_avatarId": 0, "_orbment": 0, "_levelGroup": 0} for rid in (201, 202)}
UID = "role-local-201"


class AllDesign:
    def table(self, name):
        return ROLE_ROWS if name == "role" else {**Design().table(name), **ENH_TABLES.get(name, {})} if name in ("equipment", "cost", "upgrade") else ENH_TABLES.get(name, {})

    def row(self, name, i):
        row = self.table(name).get(i)
        return row and {"_rarity": 1, **row}


@pytest.fixture
def ask():
    """发一个请求：(应答的整数, 全部消息, 计了哪些事)。失败的必须什么都没改。"""
    router = Router()
    N.register(router)

    def ask(s, cmd, args, strs, ok=E.OK):
        counted, events, before = [], Events(), copy.deepcopy(s)
        events.on("count", lambda ctx, what: counted.extend(what))
        out = router.dispatch(Ctx(None, s, design=AllDesign(), events=events), Rpc.make(S_BACKPACK, u32=[[cmd], args], u64=[[7]], strs=[strs]))
        [reply] = [m for m in out if m.index == C_BACKPACK and m.u32[0] == (cmd + 1,)]
        assert reply.u64 == ((7,),) and reply.u32[1][:2] == (0, ok)
        if ok != E.OK:
            assert s == before and out == [reply] and not counted
        return reply.u32[1], out, counted
    return ask


def bag(*recs):
    return {str(iid): {"a": n, "slot": slot, "bp": 4 if iid >= 400000 else 3, **({"attr": attr} if attr else {})} for iid, slot, n, attr in recs}


def test_enhance_takes_everything_or_nothing(ask):
    s = {"currencies": {"16": 1500}, "items": bag((T, 1, 1, None), (M, 2, 1, None), (75201, 3, 2, None))}
    ask(s, 97, [0, 1], ["", "item-1", "item-2"], E.NO_ITEMS)                          # 费用物品要 3 个，只有 2 个
    for bad in (["item-1", "item-1"], ["item-1", "item-2", "item-2"], ["item-1", "item-9"], ["item-9", "item-2"], ["item-1"], ["item-1", "?"]):
        ask(s, 97, [0, 1], ["", *bad], E.FAIL)
    ask(s, 97, [1, 1], ["", "item-1", "item-2"], E.FAIL)                              # 石英
    ask(s, 97, [], [], E.FAIL)
    s["orbments"] = {UID: {"slots": {"1": 2}}}
    ask(s, 97, [0, 1], ["", "item-1", "item-2"], E.FAIL)                              # 素材装在导力器上
    s["orbments"], s["items"]["75201"]["a"], s["currencies"]["16"] = {}, 3, 1499
    ask(s, 97, [0, 1], ["", "item-1", "item-2"], E.NO_CURRENCY)
    s["currencies"]["16"] = 1500
    reply, out, counted = ask(s, 97, [0, 1], ["", "item-1", "item-2"])
    assert reply == (0, 0, 1) and set(s["items"]) == {str(T)} and CUR.get(s, 16) == 0 and counted == ["enhance", "enhance_weapon"]
    assert s["items"][str(T)]["attr"]["enhancement"]["level"] == {"id": 1001, "lv": 1, "xp": 50}
    assert out[-1].u32[0] == (98,) and [m.index for m in out] == [C_CURRENCY, C_BACKPACK, C_BACKPACK]
    ask(s, 97, [0, 1], ["", "item-1", "item-2"], E.FAIL)                              # 连点：素材已经没了


def test_enhancing_worn_gear_refreshes_its_real_wearer(ask):
    s = {"currencies": {"16": 1500}, "items": bag((M, 2, 1, None), (75201, 3, 3, None)), "roles_owned": [201, 202],
         "equip_items": {UID: {"1": {"iid": T, "slot": 9}}}}
    _, out, _ = ask(s, 97, [0, 1], ["role-local-202", "item-9", "item-2"])              # 客户端给的角色不对也按槽找
    assert s["equip_items"][UID]["1"]["attr"]["enhancement"]["level"]["lv"] == 1 and not s["items"]
    [role] = [m for m in out if m.index == C_ROLE]
    data = json.loads(role.strs[0][0])["roles_data"]
    assert list(data) == ["201"] and data["201"]["equipment_item"]["1"]["attrs"]["enhancement"]["level"]["lv"] == 1


def test_recreate_replaces_the_target(ask):
    full = {"enhancement": {"level": {"id": 1001, "lv": 3, "xp": 0}}, "eq_extra_attr": {"eqExtraAttrData": {"1": {}}}}
    start = lambda *more: {"currencies": {"16": 6000}, "items": bag((M, 2, 1, None), (M2, 3, 1, None), (75101, 4, 100, None), *more), "item_slot_next": 20}
    uids = ["", "item-1", "item-2", "item-3"]
    s = start((T, 1, 1, full))
    ask(s, 99, [0, 1, 1], uids, E.NO_ITEMS)                                           # 要保留属性但没有安定剤
    ask(s, 99, [0, 1, 21], uids, E.FAIL)
    ask(s, 99, [0, 1], uids, E.FAIL)
    s["items"].update(bag((96, 5, 1, None)))
    reply, _, counted = ask(s, 99, [0, 1, 1], uids)
    [(key, made)] = s["items"].items()
    assert reply == (0, 0, T2) and key == str(T2) and CUR.get(s, 16) == 0 and counted == ["remake", "remake_weapon"]
    assert made["attr"]["eq_extra_attr"] == full["eq_extra_attr"] and made["attr"]["enhancement"]["level"]["lv"] == 0
    ask(s, 99, [0, 1, 1], uids, E.FAIL)                                               # 连点：目标已经没了
    s = {**start(), "roles_owned": [201], "equip_items": {UID: {"1": {"iid": T, "slot": 9, "attr": full}}}}
    ask(s, 99, [0, 1, 0], [UID, "item-9", "item-2", "item-3"])                        # 穿着的，不保留属性
    worn = s["equip_items"][UID]["1"]
    assert not s["items"] and worn["iid"] == T2 and worn["slot"] == 9 and "eq_extra_attr" not in worn["attr"]


def test_proficiency_training_is_shared_by_all_copies_of_the_role(ask):
    s = {"currencies": {"16": 250, "36": 20}, "items": bag((3001, 1, 2, None)), "roles_owned": [201], "role_dupes": {"201": [UID + "#5"]},
         "equip_lv": {"201": [0, 4]}}
    ask(s, 35, [1, 3], [UID], E.NO_CURRENCY)
    ask(s, 35, [1, 0], [UID], E.FAIL)
    ask(s, 35, [3, 1], [UID], E.FAIL)
    ask(s, 35, [1, 1], ["nobody"], E.FAIL)
    s["items"]["3001"]["a"] = 1
    ask(s, 35, [1, 2], [UID], E.NO_ITEMS)
    s["items"]["3001"]["a"] = 2
    _, out, counted = ask(s, 35, [1, 2], [UID + "#5"])
    assert s["equip_lv"]["201"] == [2, 4] and s["equip_ovr"]["201"] == [W1, 500001] and not s["items"] and CUR.get(s, 16) == 49 and counted == ["proficiency"]
    [role] = [m for m in out if m.index == C_ROLE]
    assert len(json.loads(role.strs[0][0])["roles_data"]) == 2


def test_enchanting_has_no_uses(ask):
    assert ask({}, 115, [], ["item-1"])[0] == (0, 0)
