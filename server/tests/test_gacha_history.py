"""历史卡池补回（design/gacha_history.history_rows 和 design/pack 的写表）。不依赖游戏数据，表是假的。"""
import json
import os
import sys

import pytest

DESIGN = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "design")


def load(name):
    """按路径加载 design/ 下的脚本：不能 import design 包（和旧实现的 design.py 重名，会让别的测试找错）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("t_" + name, os.path.join(DESIGN, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


H, pack = load("gacha_history"), load("pack")


def row(group, rarity, roles, ratios=None):
    return {"_id": group * 10 + rarity, "_gachaGroupId": group, "_gachaRarity": rarity, "_role": roles, "_roleRatio": ratios or [1] * len(roles)}


GACHA = [row(30100, 5, [501, 502, 503], [5, 1, 1]), row(30100, 4, [401]), row(30100, 3, [301]),             # 单人 UP
         row(30200, 5, [511, 512]), row(30200, 6, [611], [1]), row(30200, 4, [411]), row(30200, 3, [311]),                                            # 全等权重、带 ★6
         row(30400, 5, [521, 522], [3, 3]), row(30400, 4, [421, 0]),                                         # 2023 年的（带券付费那一套）
         row(30300, 5, [0, 0]), row(29999, 5, [1]), row(30500, 5, [531], [2])]                               # 空池、编号太小、组号已被占用
EXISTING = [{"_id": 30471, "_gachaGroupId": 30500, "_order": 14}, {"_id": 30300, "_gachaGroupId": 7}]
TEMPLATE = {"_id": 0, "_order": 0, "_gachaGroupId": 0, "_gachaTarget": [0] * 5, "_gachaTargetPic": [0] * 5, "_gachaTargetInfo": [0] * 5, "_startTime": "", "_endTime": ""}


def test_history_rows_follow_the_group_table_and_skip_taken_or_empty_groups():
    rows = H.history_rows(GACHA, EXISTING, TEMPLATE)
    assert [r["_id"] for r in rows] == [30100, 30200, 30400]                      # 30300 的 id 被占用、30300 组没有角色、29999 太小、30500 组已有池
    plain, six, recent = rows
    assert plain["_gachaGroupId"] == 30100 and plain["_boxType"] == 1 and plain["_gachaType"] == 2 and plain["_endTime"] < "203001010000"
    assert (plain["_ssr_ratio"], plain["_sr_ratio"], plain["_r_ratio"], plain["_ur_ratio"]) == (500, 1300, 8200, 0)
    assert (six["_ssr_ratio"], six["_sr_ratio"], six["_r_ratio"], six["_ur_ratio"]) == (800, 1700, 7000, 500)       # 组里有 ★6
    assert plain["_gachaMethod"] == 20 and plain["_gachaMethod2"] == 0 and plain["_dailyGachaMethod"] == 0
    assert recent["_gachaMethod2"] == 30005 and recent["_dailyGachaMethod"] == 76 and (recent["_spTicket4"], recent["_spTicket5"]) == (170, 171)


def test_a_group_with_one_top_prize_is_a_box_that_empties():
    box = [dict(row(30410, 5, [551, 0]), _roleNumber=[1, 0]), dict(row(30410, 4, [451, 452]), _roleNumber=[1, 1]), dict(row(30410, 2, [251, 0]), _roleNumber=[3, 0])]
    got = H.history_rows(box, EXISTING, TEMPLATE)[0]
    assert (got["_boxType"], got["_boxLimited"], got["_gachaMethod"], got["_gachaMethod2"], got["_dailyGachaMethod"]) == (0, 6, 20, 0, 0)       # 箱子收 BC，不带券和特价
    assert got["_gachaTarget"] == [551, 0, 0, 0, 0] and got["_gachaTargetInfo"] == [1, 0, 0, 0, 0]
    assert (got["_ssr_ratio"], got["_sr_ratio"], got["_r_ratio"], got["_hn_ratio"]) == (1666, 3333, 0, 5001)


def test_the_group_left_with_only_a_ticket_box_gets_a_bc_box_of_its_own():
    box = [dict(row(30464, 5, [551]), _roleNumber=[1]), dict(row(30464, 3, [351]), _roleNumber=[4])]
    (got,) = H.history_rows(box, [*EXISTING, {"_id": 30464, "_gachaGroupId": 30464, "_order": 41}], TEMPLATE)
    assert (got["_id"], got["_gachaGroupId"], got["_gachaMethod"], got["_boxLimited"]) == (30964, 30464, 20, 5)


def test_extra_groups_use_plain_prices_sort_last_and_do_not_move_the_others():
    before = {r["_id"]: r["_order"] for r in H.history_rows(GACHA, EXISTING, TEMPLATE)}
    rows = {r["_id"]: r for r in H.history_rows(GACHA + [row(31001, 5, [501, 502], [5, 1]), row(31001, 4, [401])], EXISTING, TEMPLATE)}
    assert {g: r["_order"] for g, r in rows.items() if g != 31001} == before
    assert rows[31001]["_order"] > max(before.values()) and rows[31001]["_gachaMethod2"] == 0 and rows[31001]["_gachaTarget"][1] == 501


def test_ratios_only_cover_rarities_the_group_has_and_always_sum_to_10000():
    rows = lambda *rs: [row(1, r, [1]) for r in rs]                                             # noqa: E731
    assert H.ratios(rows(3, 4, 5)) == {5: 500, 4: 1300, 3: 8200}
    assert H.ratios(rows(4, 5)) == {5: 500, 4: 9500}                                            # 没有 ★3：那份并给最低的 ★4
    assert H.ratios(rows(3, 5, 6)) == {6: 500, 5: 800, 3: 8700}                                 # 有 ★6，没有 ★4
    assert H.ratios(rows(1, 2)) == {}
    assert all(sum(H.ratios(rows(*p)).values()) == 10000 for p in ((3,), (5,), (3, 4), (4, 5, 6), (3, 6)))


def test_drop_generated_removes_only_rows_with_the_generated_time_window():
    old = [{"_id": 1, "_startTime": "201501010000", "_endTime": "205001010000"}, {"_id": 2, "_startTime": H.START, "_endTime": H.END}]
    assert [r["_id"] for r in H.drop_generated(old)] == [1]


def test_ups_match_the_catalog_and_are_capped_at_three():
    wide = [row(1, 5, list(range(1, 11)), [4] * 6 + [1] * 4)]
    assert H.ups(wide) == [1, 2, 3] and H.ups(wide) == H._catalog().ups_of(wide)[:3]


def test_ups_are_the_heaviest_top_rarity_roles_and_equal_weights_have_none():
    rows = {r["_id"]: r for r in H.history_rows(GACHA, EXISTING, TEMPLATE)}
    assert rows[30100]["_gachaTarget"] == [101, 501, 0, 0, 0] and rows[30100]["_gachaTargetInfo"] == [0, 1, 0, 0, 0]
    assert rows[30200]["_gachaTarget"] == [101, 0, 0, 0, 0] and rows[30200]["_gachaTargetInfo"] == [0] * 5          # 最高稀有度只有一个角色：不算 UP
    assert rows[30400]["_gachaTarget"][0] == 101 and len(rows[30400]["_gachaTarget"]) == 5
    assert rows[30100]["_order"] > rows[30200]["_order"] > rows[30400]["_order"]                                    # 组号越大越新，排得越前


def test_permanent_pools_come_after_the_limited_ones_and_keep_their_order():
    def box(i, order, end="203012312359", kind=2):
        return {"_id": i, "_order": order, "_gachaType": kind, "_endTime": end}
    rows = [box(1, 0), box(2, 53), box(3, 51), box(4, 11, "202306151100"), box(5, 2179, H.END), box(6, 7, kind=1)]
    once = H.permanent_last(rows)
    assert [r["_id"] for r in sorted(once, key=lambda r: r["_order"]) if r["_gachaType"] == 2] == [1, 4, 5, 3, 2]
    assert once[5] == rows[5] and rows[1]["_order"] == 53 and H.permanent_last(once) == once


def test_the_template_row_is_not_modified_and_every_new_row_has_the_full_set_of_columns():
    before = json.dumps(TEMPLATE, sort_keys=True)
    rows = H.history_rows(GACHA, EXISTING, TEMPLATE)
    assert json.dumps(TEMPLATE, sort_keys=True) == before and all(set(TEMPLATE) <= set(r) for r in rows)


def test_write_table_packs_rows_in_schema_order_and_checks_array_sizes():
    fields = [["_a", "i", None], ["_s", "s", None], ["_arr", "i", 2], ["_f", "?", None]]
    data = pack.write_table([{"_a": 7, "_s": "あ", "_arr": [1, 2], "_f": True}], fields, b"\x01\x02\x03\x04")
    assert data[:4] == b"\x01\x02\x03\x04" and data[4:8] == b"\x01\0\0\0"
    assert data[8:] == b"\x07\0\0\0" + b"\x03\0" + "あ".encode() + b"\x01\0\0\0\x02\0\0\0" + b"\x01"
    with pytest.raises(ValueError):
        pack.write_table([{"_a": 1, "_s": "", "_arr": [1], "_f": False}], fields)


def test_merge_sprites_keeps_every_existing_row_and_only_replaces_our_own_cover_rows():
    """现有的 sprite id 有大到 2 亿的，按「id ≥ 封面起点」去掉会误删几百行（实机第一次装封面时客户端崩溃）。"""
    existing = [{"_id": 1071003}, {"_id": 200070400}, {"_id": H.COVER_SPRITE}, {"_id": H.COVER_SPRITE + 440}, {"_id": H.COVER_SPRITE + H.COVER_SPAN}]
    merged = H.merge_sprites(existing, [{"_id": H.COVER_SPRITE + 7}])
    assert [r["_id"] for r in merged] == [1071003, 200070400, H.COVER_SPRITE + H.COVER_SPAN, H.COVER_SPRITE + 7]
