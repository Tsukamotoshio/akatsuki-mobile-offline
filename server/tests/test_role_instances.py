"""角色实例的增减（发角色、複製体、消耗）和 561 / 栏位满的推送（不依赖游戏数据，表是假的）。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.ids import C_GENERAL, C_ROLE                            # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.services.role_data import DUPE_PID_BASE, instances    # noqa: E402
from server.tests.test_role_data import design                      # noqa: E402


def uids(s):
    return [u for _, u, _ in instances(s)]


def test_grant_new_role_appends_and_marks_orbment_resync():
    s = {"roles_owned": [201]}
    assert N.grant(s, 302) == N.NEW
    assert s["roles_owned"] == [201, 302] and s["_orbment_dirty"] and "deploy" not in s
    assert N.grant(s, 302) == N.OWNED and s["roles_owned"] == [201, 302]


def test_grant_without_roles_owned_starts_from_the_starter():
    s = {}
    assert N.grant(s, 201) == N.OWNED and N.grant(s, 302) == N.NEW and s["roles_owned"] == [201, 302]


def test_new_role_starts_clean():
    old = "role-local-302"
    s = {"roles_owned": [201], "role_lv": {old: {"lv": 30}, "role-local-302#5": {"lv": 9}}, "role_attr_bonus": {old: {"21": 8}},
         "orbments": {old: {"master_iid": 1}}, "equip_items": {old: {"1": {"iid": 2}}}, "equip_lv": {"302": [3, 3]},
         "equip_ovr": {"302": [1, 2]}, "role_dupes": {"302": ["stale"]}, "role_base_gone": ["302"],
         "role_locked": [old], "role_uid_override": {"302": "role-local-302#5"}, "deploy": [201, 302]}
    assert N.grant(s, 302) == N.NEW
    assert s["role_lv"] == {} and s["role_attr_bonus"] == s["orbments"] == s["equip_items"] == {}
    assert s["equip_lv"] == s["equip_ovr"] == s["role_dupes"] == {} and s["role_base_gone"] == [] and s["role_locked"] == []
    assert s["role_uid_override"] == {} and s["deploy"] == [201]                         # 旧队伍里残留的拿掉
    assert uids(s) == ["role-local-201", "role-local-302"]


def test_full_roster_refuses_except_story_roles():
    s = {"roles_owned": list(range(1, 51))}
    assert N.slots_left(s) == 0 and N.grant(s, 302) == N.FULL and 302 not in s["roles_owned"]
    assert N.grant(s, 302, story=True) == N.NEW
    s["role_max_extra"] = 5
    assert N.capacity(s) == 55 and N.slots_left(s) == 4


def test_story_role_joins_the_team_when_there_is_room():
    s = {"roles_owned": [201]}
    assert N.grant(s, 302, story=True) == N.NEW and s["deploy"] == [201, 302]
    s = {"roles_owned": [201, 1, 2, 3], "deploy": [201, 1, 2, 3]}
    assert N.grant(s, 302, story=True) == N.NEW and s["deploy"] == [201, 1, 2, 3]


def test_dupes_get_fresh_serials_and_stop_at_capacity():
    s = {"roles_owned": [201], "role_dupe_serial": 7, "role_max_extra": 0}
    assert N.add_dupes(s, 201, 2) == ["role-local-201#8", "role-local-201#9"] and s["role_dupe_serial"] == 9
    s["roles_owned"] = list(range(1000, 1047)) + [201]                                      # 47 + 1 + 2 = 50 只
    assert N.add_dupes(s, 201, 3) == [] and s["role_dupe_serial"] == 9
    assert N.add_dupes({"roles_owned": [301]}, 302, 2, uid="role-local-301") == ["role-local-301"] * 2


def test_consume_a_dupe_only_removes_that_one():
    s = {"roles_owned": [201], "role_dupes": {"201": ["a", "b"]}, "role_lv": {"a": {"lv": 3}}, "role_locked": ["a"],
         "deploy_uids": ["a"], "orbments": {"a": {}}}
    assert N.consume(s, 201, "a") and uids(s) == ["role-local-201", "b"]
    assert s["role_lv"] == {} and s["role_locked"] == [] and s["deploy_uids"] == [] and s["orbments"] == {"a": {}}
    assert not N.consume(s, 201, "a") and not N.consume(s, 201, "") and not N.consume(s, 201, "role-local-302")


def test_consume_base_keeps_dupes_without_promoting_them():
    s = {"roles_owned": [201, 302], "role_dupes": {"302": ["x"]}, "deploy": [201, 302]}
    assert N.consume(s, 302, "role-local-302") and s["role_base_gone"] == ["302"]
    assert uids(s) == ["role-local-201", "x"] and not N.consume(s, 302, "role-local-302")        # 本体只能删一次
    assert N.consume(s, 302, "x") and s["roles_owned"] == [201] and s["deploy"] == [201]          # 最后一只：整个移除
    assert s["role_base_gone"] == [] and "302" not in s["role_dupes"]


def test_consume_last_instance_clears_team_uids_and_override():
    s = {"roles_owned": [201, 302], "role_uid_override": {"302": "role-local-302#4"},
         "team_sub_uids": ["role-local-302#4", "role-local-201"], "team_sub": [302]}
    assert not N.consume(s, 302, "role-local-302")                                             # 本体 uid 被覆写了
    assert N.consume(s, 302, "role-local-302#4")
    assert s["roles_owned"] == [201] and s["team_sub_uids"] == ["role-local-201"] and s["team_sub"] == []
    assert s["role_uid_override"] == {}


def test_consume_starter_when_roles_owned_is_missing():
    s = {}
    assert N.consume(s, 201, "role-local-201") and s["roles_owned"] == [] and uids(s) == []
    assert not N.consume({}, 302, "role-local-302")                                            # 没有的角色


def test_update_message_keys_instances_like_the_full_sync():
    s = {"roles_owned": [201, 302], "role_dupes": {"201": ["role-local-201#1"]}}
    index, u32, strs = N.update_message(design(), s, ["role-local-201#1", "role-local-302", "gone"], N.ITEM_DROP,
                                        lambda rid, uid, d: d.update(behavior={"id": 0}))
    roles = json.loads(strs[0][0])["roles_data"]
    assert index == C_ROLE and u32 == [[N.SYNC_ROLE], [N.ITEM_DROP]]
    assert set(roles) == {str(DUPE_PID_BASE), "302"} and roles[str(DUPE_PID_BASE)]["uid"] == "role-local-201#1"
    assert roles["302"]["behavior"] == {"id": 0}
    assert N.update_message(design(), s, ["gone"]) is None


def test_full_message_is_the_show_msg_push():
    assert N.full_message() == (C_GENERAL, [[N.SHOW_MSG], [N.ROLE_FULL_TEXT]], [[]])


def test_bridge_grant_role_rejects_when_full_and_runs_legacy_hooks_on_new():
    try:
        from server import legacy_bridge as B
        import achv
        import handlers as H
        import player_data as PD
    except Exception as e:                                                  # 旧实现要它自己的数据文件，CI 上没有
        pytest.skip("旧实现导入失败：%r" % e)
    saved = {k: getattr(H, k) for k in ("push_role_sync", "push_role_update", "push_role_update_uid", "push_role_got",
                                        "push_level_sync")}
    saved_pd = {k: getattr(PD, k) for k in ("grant_role", "add_role_dupe", "consume_role_instance", "notify_role_full",
                                            "ensure_default_quartz")}
    saved_achv = {k: getattr(achv, k) for k in ("on_daily", "on_role_get")}
    calls = []

    class Conn:
        silent = False

        def __init__(self, state):
            self.state, self.sent = state, []

        def out(self, msgs):
            self.sent.append(msgs)

    try:
        B.install_role(design())
        H.push_level_sync = lambda conn: calls.append("level")
        PD.ensure_default_quartz = lambda conn, rids: calls.append(("quartz", rids))
        achv.on_daily = lambda conn, key: calls.append(key)
        achv.on_role_get = lambda conn, rid: calls.append(("got", rid))
        full = Conn({"roles_owned": list(range(1, 51))})
        assert PD.grant_role(full, 302) is False and len(full.sent) == 1 and calls == []    # 只发了提示
        conn = Conn({"roles_owned": [201]})
        assert PD.grant_role(conn, 302) is True and conn.state["roles_owned"] == [201, 302]
        assert calls == [("quartz", [302]), "level", "d_role_get", ("got", 302)]
        assert PD.grant_role(conn, 302) is False                                           # 已经有了
        assert PD.add_role_dupe(conn, 302) == ["role-local-302#1"]
        assert PD.consume_role_instance(conn, 302, "role-local-302#1") is True
    finally:
        for k, v in saved.items():
            setattr(H, k, v)
        for k, v in saved_pd.items():
            setattr(PD, k, v)
        for k, v in saved_achv.items():
            setattr(achv, k, v)
