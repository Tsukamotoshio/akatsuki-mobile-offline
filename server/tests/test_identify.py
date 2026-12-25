"""鉴定（桥层）：一叠每个各抽一次；解析不了、角色栏不够的保留不扣；再点一次什么也没有。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


class Design:
    def table(self, name):
        return {
            "item": {700: {"_class": 8, "_param1": 50, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     701: {"_class": 8, "_param1": 99, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     702: {"_class": 8, "_param1": 51, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     703: {"_class": 8, "_param1": 52, "_param2": 0, "_setting": 22, "_storage_stack": 99},
                     800: {"_class": 3, "_setting": 17, "_storage_stack": 999}},
            "item_setting": {17: {"_backpack_group": 1}, 22: {"_backpack_group": 4}},
            "giftbox": {},
            "role": {9998: {"_id": 9998}},
            "itemdrop": {50: {"_type": [2], "_item": [800], "_amount": [2]},
                         51: {"_type": [3], "_item": [9999], "_amount": [1]},
                         52: {"_type": [3], "_item": [9998], "_amount": [1]}},
        }.get(name, {})


class Conn:
    def __init__(self, items):
        self.state, self.pushed = {"items": items, "item_slot_next": 10}, []

    def push(self, index, **kw):
        self.pushed.append(kw)


def test_identify_all():
    try:
        from server import legacy_bridge as B
        import items as IT
        import player_data as PD
        import quests as Q
        import rewards as RW
    except Exception as e:                                         # CI 没有旧实现的运行数据
        import pytest
        pytest.skip("旧实现导入失败：%r" % e)
    keep = {(m, n): getattr(m, n) for m, n in ((RW, "identify_all"), (RW, "identify_container"), (RW, "grant_result"), (Q, "persist"),
                                             (PD, "role_slots_left"), (IT, "grant"), (IT, "take_slot"),
                                             (IT, "take"), (IT, "remove"), (IT, "count"), (IT, "bag_for_item"),
                                             (IT, "push_types"), (IT, "sync_json"), (IT, "move_rucksack_to_storage"))}
    try:
        Q.persist = lambda conn: None
        PD.role_slots_left = lambda conn: 0                         # 角色栏满
        B.install_backpack(Design())
        B.install_identify(Design())
        c = Conn({"700": {"a": 3, "slot": 1, "bp": 6}, "701": {"a": 1, "slot": 2, "bp": 6},
                  "702": {"a": 1, "slot": 3, "bp": 6}})
        payload, _ = RW.identify_all(c)
        assert payload["identify"]["item"] == {"800": 6}                # 3 个各抽一次 × 2
        assert set(c.state["items"]) == {"701", "702", "800"}            # 池不存在的、出角色但栏满的都留着
        assert RW.identify_all(c) == (None, None)                       # 再点一次：没有能鉴定的
        PD.role_slots_left, given = (lambda conn: 5), []
        RW.grant_result = lambda conn, result, tag=None: given.append(result["roles"])
        c = Conn({"702": {"a": 1, "slot": 3, "bp": 6}, "703": {"a": 1, "slot": 4, "bp": 6}})
        RW.identify_all(c)
        assert given == [{9998: 1}] and set(c.state["items"]) == {"702"}   # 栏够了：角色表里有的能出，没有的（9999）留着
    finally:
        for (m, n), f in keep.items():
            setattr(m, n, f)


def test_role_grant_is_saved():
    """grant_result 发角色只改内存；桥包了一层，发完要落盘（实机丢过鉴定出的 5 只みっしぃ）。"""
    try:
        from server import legacy_bridge as B
        import design as D
        import quests as Q
        import rewards as RW
        import training as T
        D.table("giftbox")
    except Exception as e:                                         # CI 没有旧实现的运行数据
        import pytest
        pytest.skip("没有旧实现的运行数据：%r" % e)
    keep = {(m, n): getattr(m, n) for m, n in ((RW, "grant_result"), (RW, "roll_itemdrop_into"), (RW, "open_giftbox_into"),
                                             (RW, "resolve_group"), (Q, "persist"), (T, "backfill_stage_drops"))}
    saved = []
    try:
        B.install_rewards()
        Q.persist = lambda conn: saved.append(dict(conn.state))
        keep_inner = keep[(RW, "grant_result")]
        c = Conn({})
        RW.grant_result(c, {"currency": {}, "items": {}, "roles": {}})
        assert saved, "发奖后没有落盘"
        assert keep_inner is not RW.grant_result
    finally:
        for (m, n), f in keep.items():
            setattr(m, n, f)
