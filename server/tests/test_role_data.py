"""角色同步里每个实例的 RoleData（services/role_data）：实例列举和逐字段的来源（不依赖游戏数据，表是假的）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import role_data as R                         # noqa: E402


def role(rid, group, avatar=0, orbment=7, level_group=1, weapon=500001, armor=400001):
    return {"_id": rid, "_roleGroup": group, "_avatarId": avatar, "_orbment": orbment, "_levelGroup": level_group,
            "_weapon": weapon, "_armor": armor, "_craftGroup": 0}


class Design:
    def __init__(self, **tables):
        self.tables = tables

    def table(self, name):
        return self.tables.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def design():
    return Design(
        role={r["_id"]: r for r in (role(201, 201, avatar=201), role(302, 301), role(62105, 621, avatar=62101),
                                    role(62106, 621, avatar=62101), role(62112, 621, avatar=62112),
                                    role(70005, 700, avatar=70005, orbment=0, level_group=9), role(501, 501, level_group=2))},
        level={1: {"_lvMin": 1, "_lvMax": 80}, 2: {"_lvMin": 30, "_lvMax": 30}},
        orbment={7: {"_id": 7, "_defaultMasterQuartz": 0, "_slotDefaultRanks": [1, 0, 0, 0, 1, 1],
                     "_slotDefaultQuartzs": [302001, 0, 0, 0, 0, 0],
                     "_slotCostsOnUpgrade": ["150011", "150013,150014", "150012", "", "150013", "150012"],
                     "_slotEpsOnUpgrade": ["37", "75,90", "50", "", "75", "50"]}},
        equipment={500001: {"_nextEquipId": 500002}, 500002: {"_nextEquipId": 500003}, 500003: {"_nextEquipId": 0},
                   400001: {"_nextEquipId": 0}},
        item={410000: {"_enhancedItem": 410000}, 65162: {"_enhancedItem": 65002}, 7: {"_enhancedItem": 0}},
        enhanced_item={410000: {"_levelGroup": 2001, "_equippedTimes": 3}, 65002: {"_levelGroup": 2002, "_equippedTimes": -1}},
    )


D = design()


def payload(state, doing=()):
    return R.RoleData(D).payload(state, doing)


def test_instances_list_base_then_dupes_with_global_dupe_numbers():
    state = {"roles_owned": [201, 302, 62105], "role_dupes": {"201": ["role-local-201#3"], "62105": ["a#1", "a#2"]},
             "role_base_gone": ["302"], "role_uid_override": {"62105": "role-local-62105#9"}}
    assert R.instances(state) == [(201, "role-local-201", 201), (R.DUPE_PID_BASE, "role-local-201#3", 201),
                                  (62105, "role-local-62105#9", 62105),
                                  (R.DUPE_PID_BASE + 1, "a#1", 62105), (R.DUPE_PID_BASE + 2, "a#2", 62105)]
    assert R.instances({}) == [(201, "role-local-201", 201)]                 # 没有 roles_owned：只有初始角色


def test_a_fresh_role_gets_table_defaults():
    data = payload({})["201"]
    assert data == {"id": 201, "uid": "role-local-201", "level": 1, "equipment": [500001, 400001, 0],
                    "equipment_lv": [0, 0, 0], "orbment": [0, 1, 0, 0, 0, 1, 1],
                    "quartz": [0, 302001, 0, 0, 0, 0, 0], "locked": False, "faction": 0, "avatar": {"201": 0}}


def test_level_is_per_instance_and_clamped_to_the_level_group():
    state = {"roles_owned": [201, 501], "role_dupes": {"201": ["role-local-201#1"]},
             "role_lv": {"role-local-201": {"lv": 95, "xp": 3}, "201": {"lv": 7}}}
    out = payload(state)
    assert out["201"]["level"] == 80                                         # 钳到 lvMax
    assert out[str(R.DUPE_PID_BASE)]["level"] == 1                           # 複製体不借本体的、也不读按 id 的老记录
    assert out["501"]["level"] == 30                                         # 没记录：lvMin（固定等级组）
    assert payload({"roles_owned": [201], "role_lv": {"201": {"lv": 7}}})["201"]["level"] == 7   # 老存档按 id 记


def test_equipment_follows_upgrade_chain_and_ignores_dirty_overrides():
    out = payload({"roles_owned": [201, 302], "equip_lv": {"201": [4, 2]},
                   "equip_ovr": {"201": [500003, 0], "302": [410000, 0]}})
    assert out["201"]["equipment"] == [500003, 400001, 0] and out["201"]["equipment_lv"] == [4, 2, 0]
    assert out["302"]["equipment"] == [500001, 400001, 0]                    # 410000 是物品 id，不在链上


def test_worn_items_keep_their_equip_count_and_get_no_set_bonus():
    worn = {"1": {"iid": 410000, "slot": 12, "attr": {"enhancement": {"level": {"lv": 3, "xp": 40}, "equipped_times": 2}}},
            "3": {"iid": 65162, "slot": 15}, "4": {"iid": 0, "slot": 16}, "2": "junk"}
    out = payload({"roles_owned": [201, 302], "equip_items": {"role-local-201": worn}})
    items = out["201"]["equipment_item"]
    assert set(items) == {"1", "3"} and "equipment_item" not in out["302"]
    assert items["1"] == {"iid": 410000, "uid": "item-12", "quantity": 1, "capacity": 1, "attrs": {"enhancement": {
        "level": {"id": 2001, "lv": 3, "xp": 40}, "equipped_times": 2, "max_equipped_times": 3}}}
    # 饰品：没有 enhancement 块，按物品的强化行补（物品 id 和强化行 id 不同，客户端自己查会查成 0 次）
    assert items["3"]["attrs"]["enhancement"] == {"level": {"id": 2002, "lv": 0, "xp": 0}, "equipped_times": -1,
                                                  "max_equipped_times": -1}
    assert worn["1"]["attr"]["enhancement"]["equipped_times"] == 2                             # 不改存档


def test_orbment_ranks_use_saved_values_clamped_to_the_slot_maximum():
    state = {"orbments": {"role-local-201": {"ranks": {"1": 5, "2": 3, "4": 2, "3": 1}}}}
    # 槽 1 最高 2；槽 2 有两级升级 → 最高 3；槽 4 没有升级数据 → 最高 1；槽 5、6 用默认
    assert payload(state)["201"]["orbment"] == [0, 2, 3, 1, 1, 1, 1]


def test_quartz_uses_saved_master_and_slots_and_keeps_removed_slots_empty():
    state = {"orbments": {"role-local-201": {"master_iid": 92016, "iids": {"1": 0, "3": 301010, "7": 5, "x": 6}}}}
    assert payload(state)["201"]["quartz"] == [92016, 0, 0, 301010, 0, 0, 0]
    state = {"orbments": {"role-local-201": {"iids": {"2": 301011}}}}
    assert payload(state)["201"]["quartz"] == [0, 302001, 301011, 0, 0, 0, 0]       # 没动过主石英：默认（0）


def test_role_without_orbment_row_gets_empty_arrays():
    data = payload({"roles_owned": [70005]})["70005"]
    assert data["orbment"] == [0] * 7 and data["quartz"] == [0] * 7 and data["level"] == 1   # 也没有等级组


def test_avatar_lists_the_group_costumes_from_owned_roles_and_unlocks():
    state = {"roles_owned": [62106, 302], "avatar_unlock": [62112, 201, "bad"], "avatar_lv": {"62112": 2}}
    out = payload(state)
    assert out["62106"]["avatar"] == {"62101": 0, "62112": 2}                # 201 是别的组
    assert "avatar" not in out["302"]                                        # 没有换装的角色不发


def test_a_recorded_role_only_has_its_own_costumes():
    state = {"roles_owned": [62106, 62112], "role_dupes": {"62106": ["d1"]}, "avatar_unlock": [62112], "role_avatars": {"role-local-62106": {}, "d1": {"62112": 3}}}
    out = payload(state)
    assert out["62106"]["avatar"] == {"62101": 0} and out[str(R.DUPE_PID_BASE)]["avatar"] == {"62101": 0, "62112": 3}
    assert out["62112"]["avatar"] == {"62101": 0, "62112": 0}                # 没有记录的老角色照旧


def test_attr_bonus_and_lock_are_per_instance():
    state = {"roles_owned": [201], "role_dupes": {"201": ["role-local-201#1"]},
             "role_attr_bonus": {"role-local-201#1": {"21": 3}}, "role_locked": ["role-local-201"]}
    out = payload(state)
    base, dupe = out["201"], out[str(R.DUPE_PID_BASE)]
    assert base["locked"] and not dupe["locked"]
    assert "attr_bonus" not in base and dupe["attr_bonus"] == {"21": 3}


def test_unknown_roles_are_left_out_and_only_busy_ones_carry_a_behavior():
    out = payload({"roles_owned": [201, 302, 99999]}, {"role-local-201": 2})
    assert list(out) == ["201", "302"] and out["201"]["behavior"] == {"id": 2, "is_real": True} and "behavior" not in out["302"]


def test_payload_does_not_change_the_save():
    import copy
    state = {"roles_owned": [201, 62106], "role_dupes": {"201": ["role-local-201#1"]},
             "role_lv": {"201": {"lv": 7}}, "equip_ovr": {"201": [500002, 0]}, "avatar_unlock": [62112],
             "orbments": {"role-local-201": {"ranks": {"1": 9}, "master_iid": 1, "iids": {"2": 3}}},
             "equip_items": {"role-local-201": {"1": {"iid": 410000, "slot": 3, "attr": {"enhancement": {"level": {"lv": 1}}}}}},
             "role_attr_bonus": {"role-local-201": {"21": 1}}, "role_locked": ["role-local-201#1"]}
    before = copy.deepcopy(state)
    payload(state)
    assert state == before
