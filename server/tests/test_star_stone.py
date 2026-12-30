"""星石和星盘：镶嵌、取下、强化、LINE（services/star_stone 和两个模块）。不依赖游戏数据，表是假的。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.core.events import Events                              # noqa: E402
from server.ids import C_BACKPACK, C_STAR_PLATE, C_STAR_STONE, S_STAR_PLATE, S_STAR_STONE  # noqa: E402
from server.modules import star_plate as PL                        # noqa: E402
from server.modules import star_stone as SS                        # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import gifts                                  # noqa: E402
from server.services import star_stone as S                        # noqa: E402
from server.services.role_training import Failed                   # noqa: E402
from server.tests.test_role_training import Design as Base, TABLES as BASE_TABLES, cmds, role, state  # noqa: E402

TABLES = copy.deepcopy(BASE_TABLES)
EARTH, WATER = 1, 2
STONE_A, STONE_B, STONE_C = 410001, 410002, 410003          # 地属（组 1）/ 水属（组 2）/ 地属（组 1，和 A 同组）
TABLES["role"][201] = dict(role(201, 201))
TABLES["item"].update({i: {"_class": 16, "_param1": p, "_rarity": 1, "_setting": 14, "_storage_stack": 1} for i, p in
                       ((STONE_A, 1), (STONE_B, 2), (STONE_C, 3))})
TABLES["star_stone"] = {1: {"_slotElementType": EARTH, "_element1": 3, "_insertGroup": 1, "_levelGroup": 2001, "_upgradePrice": 9100, "_expGroup": 5},
                        2: {"_slotElementType": WATER, "_element2": 3, "_insertGroup": 2, "_levelGroup": 2001, "_upgradePrice": 9100, "_expGroup": 5},
                        3: {"_slotElementType": EARTH, "_element1": 3, "_insertGroup": 1, "_levelGroup": 2001, "_upgradePrice": 9100, "_expGroup": 5}}
TABLES["level"][2001] = {"_lvMin": 1, "_lvMax": 3, "_ivalIdStart": 61}
TABLES["level_ival"].update({61: {"_xpCap": 100, "_lvAutoUpdate": True}, 62: {"_xpCap": 200, "_lvAutoUpdate": True}, 63: {"_xpCap": 0, "_lvAutoUpdate": True}})
TABLES["item_exp"] = {1: {"_group": 5, "_lv": 1, "_exp": 60}, 2: {"_group": 5, "_lv": 2, "_exp": 150}}
TABLES.setdefault("cost", {})[9100] = {"_currType": [16], "_currAmount": [1000], "_itemId": [], "_itemAmount": []}
TABLES["cost"][9200] = {"_currType": [16], "_currAmount": [500], "_itemId": [3067], "_itemAmount": [1]}
TABLES["item"][3067] = {"_class": 3, "_setting": 14, "_storage_stack": 999}
# 角色组 201 的星盘：LINE 1 的孔 1 要地属、孔 2 要水属，有效孔是 1、2；LINE 2 要花费 9200 开放
TABLES["star_plate"] = {1: {"_roleGroup": 201, "_slotSkillGroup": 1, "_level": 1, "_slotElement": "1,2", "_activeSlot": "1,2", "_openSlotCostId": 0},
                        2: {"_roleGroup": 201, "_slotSkillGroup": 2, "_level": 1, "_slotElement": "1,2", "_activeSlot": "1", "_openSlotCostId": 9200}}


class Design(Base):
    def table(self, name):
        return TABLES.get(name, {})


U = "role-local-201"


def stone(slot, iid):
    return "%d@%d" % (iid, slot), {"a": 1, "slot": slot, "bp": 8, "loc": 3}


def setup(*stones, **extra):
    s = state(roles_owned=[201], items=dict(stones), item_slot_next=100, currencies={"16": [5000, 0]})
    s.update(extra)
    return s


def test_a_new_stone_carries_its_data_and_the_client_hears_of_it():
    s, router, events = setup(), Router(), Events()
    SS.subscribe(events)
    router.route(S_STAR_STONE, 99)(lambda ctx, rpc: gifts.give(ctx, {"items": {STONE_A: 2, 3067: 1}}))
    out = router.dispatch(Ctx(None, s, design=Design(), events=events), Rpc.make(S_STAR_STONE, u32=[[99]]))
    stones = [rec for key, rec in s["items"].items() if key.startswith(str(STONE_A))]
    assert [rec["attr"]["star_stone"]["star_stone_uid"] for rec in stones] == ["item-%d" % rec["slot"] for rec in stones] and len(stones) == 2
    assert [m.index for m in out] == [C_BACKPACK, C_STAR_STONE, C_STAR_STONE] and '"star_stone"' in out[0].strs[0][0]
    assert [m.strs[0][0] for m in out[1:]] == ["item-%d" % rec["slot"] for rec in stones]


def test_stones_without_data_get_it_at_login():
    s, events = setup(("%d" % STONE_A, {"a": 1, "slot": 5, "bp": 16}), ("3067", {"a": 1, "slot": 6, "bp": 5})), Events()
    SS.subscribe(events)
    ctx = Ctx(None, s, design=Design(), events=events)
    ctx.emit("login")
    ctx.commit()
    assert s["items"][str(STONE_A)]["attr"]["star_stone"]["item_id"] == STONE_A and "attr" not in s["items"]["3067"] and not ctx.out


A_, B_, C_, D_ = stone(10, STONE_A), stone(11, STONE_B), stone(12, STONE_C), stone(13, STONE_A)


def test_new_stone_has_attributes_by_rank_and_a_stable_seed():
    st = S.Stones(Design())
    ss = st.new_stone(STONE_A, 10)
    assert ss["star_stone_uid"] == "item-10" and ss["level_tbl"] == {"id": 2001, "type": 0, "uid": "item-10", "lv": 1, "xp": 0}
    assert len(ss["attr_list"]) == 1 and next(iter(ss["attr_list"].values()))["value"] in (50, 100, 5, 10, 15, 30)
    assert st.new_stone(STONE_A, 10)["attr_list"] == ss["attr_list"]


def test_insert_checks_the_socket_element_and_the_insert_group_and_sums_attrs():
    s = setup(A_, B_, C_, star_plates={U: {"role_group_id": 201, "choose_slot_skill_group_id": 1}})        # 选了 LINE 1：孔 1 地属、孔 2 水属
    st = S.Stones(Design())
    r = st.insert(s, 201, 1, U, "item-10")
    assert r["plates"] == [U] and s["star_plates"][U]["star_stone_list"] == {"1": "item-10"}
    assert [a["value"] for a in s["star_plates"][U]["attr_sum_list"].values()] == [v["value"] for v in st.find(s, "item-10")[3]["attr_list"].values()]
    with pytest.raises(Failed):
        st.insert(s, 201, 1, U, "item-11")                                          # 孔 1 要地属，B 是水属
    with pytest.raises(Failed):
        st.insert(s, 201, 2, U, "item-12")                                          # 孔 2 要水属（C 是地属）
    s["star_plates"][U]["choose_slot_skill_group_id"] = 0
    before = copy.deepcopy(s)
    with pytest.raises(Failed):
        st.insert(s, 201, 5, U, "item-12")                                          # 孔 5 不限元素，但 C 和已镶的 A 同 _insertGroup
    assert s == before
    st.insert(s, 201, 2, U, "item-11")
    assert s["star_plates"][U]["star_stone_list"] == {"1": "item-10", "2": "item-11"}


def test_taking_out_clears_the_link_and_the_sum():
    s = setup(A_)
    st = S.Stones(Design())
    st.insert(s, 201, 1, U, "item-10")
    assert st.take_out(s, 1, "item-10")["plates"] == [U]
    assert s["star_plates"][U]["star_stone_list"] == {} and s["star_plates"][U]["attr_sum_list"] == {}
    assert st.find(s, "item-10")[3]["insert_plate_role_uid"] == ""


def test_strengthen_eats_the_materials_levels_up_and_pays_by_the_progress_ratio():
    s = setup(A_, D_, C_)
    st = S.Stones(Design())
    r = st.strengthen(s, ["item-12", "item-13", "item-10"])                          # 吃 C 和 D（各 60 经验）→ 目标 120 经验：1 → 2 级、多出 20
    level = st.find(s, "item-10")[3]["level_tbl"]
    assert (level["lv"], level["xp"]) == (2, 20) and r["removed"] == ["item-12", "item-13"]
    assert s["currencies"]["16"] == [5000 - 1000 - 100, 0]                          # 第 1 级吃满 1000，第 2 级 20 / 200 = 0.1 → 100
    assert sorted(s["items"]) == ["%d@10" % STONE_A]


def test_strengthen_refusals_change_nothing():
    base = setup(A_, D_, C_)
    st = S.Stones(Design())
    st.insert(base, 201, 1, U, "item-12")                                            # C 已镶嵌，不能当素材
    for uids in (["item-10"], ["item-12", "item-10"], ["item-99", "item-10"], ["item-10", "item-10"]):
        s = copy.deepcopy(base)
        with pytest.raises(Failed):
            st.strengthen(s, uids)
        assert s == base
    poor = copy.deepcopy(base)
    poor["currencies"]["16"] = [10, 0]
    with pytest.raises(Failed):
        st.strengthen(poor, ["item-13", "item-10"])
    assert poor["currencies"]["16"] == [10, 0] and "%d@13" % STONE_A in poor["items"]


def test_open_line_pays_the_cost_row():
    s = setup()
    s["items"]["3067"] = {"a": 2, "slot": 50, "bp": 9, "loc": 3}
    st = S.Stones(Design())
    r = st.open_line(s, U, 2)
    assert s["star_plates"][U]["open_slot_skill_group_list"] == {"2": 1} and s["currencies"]["16"] == [4500, 0] and s["items"]["3067"]["a"] == 1
    assert r["updates"]
    with pytest.raises(Failed):
        st.open_line(setup(), U, 2)                                                    # 没有設計図
    with pytest.raises(Failed):
        st.open_line(setup(), U, 9)


def call(session, index, cmd, ints, texts):
    router = Router()
    SS.register(router)
    PL.register(router)
    ctx = Ctx(None, session, design=Design())
    return router.dispatch(ctx, Rpc.make(index, u32=[[cmd], list(ints)], strs=[list(texts)]))


def test_stones_made_under_the_old_rule_raise_the_maximum_after_login():
    session = setup(A_, B_, star_plates={U: {"role_group_id": 201, "star_stone_list": {"1": "item-10"}, "attr_sum_list": {"0": {"id": 3, "value_type": 1, "value": 5}}}})
    session["items"][A_[0]]["attr"] = {"star_stone": {**S.Stones(Design()).new_stone(STONE_A, 10), "attr_ver": 2, "attr_list": {"0": {"id": 3, "value_type": 1, "value": 5}}}}
    ctx = Ctx(None, session, design=Design())
    SS.fill_data(ctx)
    ctx.commit()
    mine = session["items"][A_[0]]["attr"]["star_stone"]
    assert mine["attr_ver"] == S.ATTR_VER and mine["attr_list"]["0"]["id"] in S._ATTR_IDS and not {1, 3} & set(S._ATTR_IDS)
    assert session["star_plates"][U]["attr_sum_list"]["0"] == mine["attr_list"]["0"]


def test_the_plate_tells_the_client_the_element_sums_and_what_sits_where():
    st, s = S.Stones(Design()), setup(A_, B_, star_plates={U: {}})
    told = lambda: json.loads(st.plate_json(s, U, 201))
    assert told()["all_stone_element_sum_tbl"] == {str(i): 0 for i in range(1, 8)} and told()["star_stone_element_type_list"] == {}
    s["star_plates"][U]["star_stone_list"] = {"1": "item-10", "2": "item-11"}
    assert told()["all_stone_element_sum_tbl"] == {**{str(i): 0 for i in range(1, 8)}, "1": 3, "2": 3}
    assert told()["star_stone_element_type_list"] == {"1": EARTH, "2": WATER}
    s["star_plates"][U]["choose_slot_skill_group_id"] = 2                               # LINE 2 只有孔 1 有效
    assert told()["all_stone_element_sum_tbl"]["1"] == 3 and told()["all_stone_element_sum_tbl"]["2"] == 0


def test_routes_push_the_stone_then_the_plate_and_failures_push_the_current_state():
    session = setup(A_, D_)
    out = call(session, S_STAR_STONE, SS.INSERT, [201, 1], [U + ",item-10"])
    assert cmds(out) == [(C_STAR_STONE, 1), (C_STAR_PLATE, 1)] and json.loads(out[0].strs[0][1])["insert_plate_role_uid"] == U
    assert json.loads(out[1].strs[0][1])["star_stone_list"] == {"1": "item-10"} and session["star_plates"][U]["star_stone_list"] == {"1": "item-10"}
    out = call(session, S_STAR_STONE, SS.STRENGTHEN, [], ["item-13,item-10"])
    assert cmds(out)[0] == (C_BACKPACK, 145) and (C_STAR_STONE, 2) in cmds(out) and (C_STAR_STONE, 1) in cmds(out)
    before = copy.deepcopy(session)
    out = call(session, S_STAR_STONE, SS.INSERT, [201, 1], [U + ",item-99"])
    assert session == before and cmds(out) == []
    out = call(session, S_STAR_PLATE, PL.CHOOSE, [2], [U])                             # 还没开放的 LINE：不换，重推原样
    assert cmds(out) == [(C_STAR_PLATE, 1)] and session["star_plates"][U]["choose_slot_skill_group_id"] == 0
    session["star_plates"][U]["open_slot_skill_group_list"] = {"2": 1}
    out = call(session, S_STAR_PLATE, PL.CHOOSE, [2], [U])
    assert cmds(out) == [(C_STAR_PLATE, 1)] and session["star_plates"][U]["choose_slot_skill_group_id"] == 2
    session["star_plates"][U]["open_slot_skill_group_list"] = {}
    out = call(session, S_STAR_PLATE, PL.OPEN, [2], [U])                               # 没有設計図：不开放，重推原样
    assert json.loads(out[0].strs[0][1])["open_slot_skill_group_list"] == {} and "2" not in session["star_plates"][U]["open_slot_skill_group_list"]


def test_new_plates_carry_their_version_and_open_line_is_idempotent():
    s = setup()
    s["items"]["3067"] = {"a": 5, "slot": 50, "bp": 9, "loc": 3}
    st = S.Stones(Design())
    st.open_line(s, U, 2)
    assert s["star_plates"][U]["_v"] == 2
    paid = copy.deepcopy(s)
    assert st.open_line(s, U, 2) == {"changes": [], "updates": []} and s == paid               # 连点第二次：不再收费


def test_removing_a_role_unlinks_its_plate_and_stones():
    from server.services.role_instances import consume
    s = setup(A_, roles_owned=[201, 204], star_plates={"role-local-204": {"role_group_id": 200, "star_stone_list": {"1": "item-10"}}})
    s["items"]["%d@10" % STONE_A]["attr"] = {"star_stone": {"insert_plate_role_uid": "role-local-204"}}
    assert consume(s, 204, "role-local-204") and "role-local-204" not in s["star_plates"]
    assert s["items"]["%d@10" % STONE_A]["attr"]["star_stone"]["insert_plate_role_uid"] == ""


def test_a_plate_without_a_role_group_gets_it_and_a_known_group_stays():
    s = {"star_plates": {U: {"role_group_id": 0}}}
    st = S.Stones(Design())
    assert st.plate(s, U, 201)["role_group_id"] == 201
    assert st.plate(s, U, 0)["role_group_id"] == 201


def test_strengthen_that_gives_no_exp_is_refused():
    s = setup(A_, D_)
    s["items"]["%d@13" % STONE_A]["attr"] = {"star_stone": {"star_stone_uid": "item-13", "level_tbl": {"id": 2001, "lv": 3, "xp": 0}}}   # 3 级的素材：item_exp 里没有这一级
    with pytest.raises(Failed):
        S.Stones(Design()).strengthen(s, ["item-13", "item-10"])
    assert sorted(s["items"]) == ["%d@10" % STONE_A, "%d@13" % STONE_A] and s["currencies"] == {"16": [5000, 0]}        # 素材和钱都没动


def test_which_line_rows_work():
    """有效孔里的星石元素够、又学了那个技能组，才有效；取最高的一级。"""
    needs = {11: (200001, 1, (3, 0)), 12: (200001, 2, (3, 3)), 13: (200001, 3, (9, 0)), 14: (200021, 1, (3, 0)), 15: (200031, 1, (0, 0))}
    rows = {i: {"_id": i, "_roleGroup": 201, "_slotSkillGroup": 1, "_level": lv, "_activeSlot": "1,2", "_skillGroup": group, **{"_element%dNeed" % e: need[e - 1] if e < 3 else 0 for e in range(1, 8)}} for i, (group, lv, need) in needs.items()}

    class Plates(Design):
        def table(self, name):
            return rows if name == "star_plate" else super().table(name)

    s, stones = setup(stone(10, STONE_A), stone(11, STONE_B)), S.Stones(Plates())
    entry = stones.plate(s, U, 201)
    assert stones.line_rows(s, U, 201, [200001, 200023]) == []     # 没选 LINE
    entry.update(choose_slot_skill_group_id=1, star_stone_list={"1": S.uid_of_slot(10), "3": S.uid_of_slot(11)})
    assert stones.line_rows(s, U, 201, [200001, 200023]) == [11, 14]      # 孔 3 不是有效孔；200023 是 200021 的第 3 级
    entry["star_stone_list"]["2"] = S.uid_of_slot(11)
    assert stones.line_rows(s, U, 201, [200001]) == [12]
    assert stones.line_rows(s, "role-local-9", 201, [200001]) == []
