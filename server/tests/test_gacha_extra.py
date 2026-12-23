"""补缺的卡池组（design/gacha_extra）：找出缺的名字、照同类的池抄、只换 UP / 头奖。数据是假的。"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from server.services import gacha_catalog, original_periods            # noqa: E402

_spec = importlib.util.spec_from_file_location("t_gacha_extra", os.path.join(ROOT, "design", "gacha_extra.py"))
E = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(E)


def row(group, n, rarity, roles, ratios):
    return {"_id": group * 100 + n, "_gachaGroupId": group, "_gachaRarity": rarity, "_role": roles, "_roleRatio": ratios, "_jackpotEffect": 1}


ROWS = [row(30001, 1, 5, [105, 205, 305], [5, 1, 1]), row(30001, 2, 4, [104], [1]), row(30002, 1, 5, [205, 105], [5, 1]), row(30003, 1, 5, [105], [1]), row(30003, 2, 4, [104], [1])]


def item(gid, kind, up, cast, day=None, column="特設ガチャ"):
    names = {105: "レン", 205: "リーシャ", 305: "エマ"}
    return {"id": gid, "group": gid, "kind": kind, "up": up, "cast": cast, "up_names": [names[r] for r in up], "pool_names": [names[r] for r in cast],
            "date": day, "column": column if day else None, "cover": None}


ITEMS = [item(30001, "single_up", [105], [105], "2020-01-01"), item(30002, "single_up", [205], [205], "2020-06-01", "FES記念ガチャ"), item(30003, "no_up", [], [105])]
ROLES = {105: "レン", 205: "リーシャ", 305: "エマ", 405: "エマ・ミルスティン"}


def banner(start, names, column="特設ガチャ"):
    return {"file": "x.png", "column": column, "start": start, "end": "2030-01-01", "names": names}


def test_missing_collects_the_first_date_of_names_without_a_pool():
    got = E.missing(ITEMS, [banner("2020-05-01", ["エマ", "レン"]), banner("2020-04-01", ["エマ"]), banner("2020-03-01", ["リーシャ"], "BOX支援ガチャ")], original_periods)
    assert got == {"up": [("2020-04-01", "エマ")], "box": [("2020-03-01", "リーシャ")]}


def test_groups_are_copied_from_the_same_kind_of_pool_with_only_the_head_swapped():
    wanted = {"up": [("2020-05-30", "エマ"), ("2020-05-31", "エマ（再）"), ("2020-06-01", "いない")], "box": [("2020-03-01", "リーシャ")]}
    ids = {}
    rows, made, skipped = E.build(ROWS, ITEMS, wanted, ROLES, gacha_catalog, ids)
    assert ids == {"up": {"305": 31001}, "box": {"205": 32001}}
    assert made == [(31001, "up", "エマ", 30001), (32001, "box", "リーシャ", 30003)] and skipped == ["いない"]        # FES 的池更近也不抄
    assert rows == [row(31001, 1, 5, [305, 205, 0], [5, 1, 0]), row(31001, 2, 4, [104], [1]),                       # エマ 原来在池里的那一格清空
                    row(32001, 1, 5, [205], [1]), row(32001, 2, 4, [104], [1])]
    assert all(E.is_extra(r) for r in rows) and not any(E.is_extra(r) for r in ROWS)


def test_issued_group_numbers_never_move_when_an_earlier_pool_turns_up():
    ids = {"up": {"305": 31001}}
    made = E.build(ROWS, ITEMS, {"up": [("2019-01-01", "リーシャ"), ("2020-05-30", "エマ")], "box": []}, ROLES, gacha_catalog, ids)[1]
    assert [(group, name) for group, _, name, _ in made] == [(31002, "リーシャ"), (31001, "エマ")] and ids["up"] == {"305": 31001, "205": 31002}


def test_pick_role_prefers_the_one_already_seen_in_pools():
    same = gacha_catalog.same_name
    assert E.pick_role("エマ", ROLES, {405}, same) == 405 and E.pick_role("エマ", ROLES, set(), same) == 305 and E.pick_role("ヨナ", ROLES, set(), same) is None


def test_story_only_roles_are_not_playable():
    class Design:
        def row(self, table, rid):
            return {1: {"_charGachaCard": 9}, 2: {"_charGachaCard": 0}}.get(rid)
    assert E.playable(Design(), {"_craftGroup": 7, "_modelInfo": 1})
    assert not E.playable(Design(), {"_craftGroup": 0, "_modelInfo": 1}) and not E.playable(Design(), {"_craftGroup": 7, "_modelInfo": 2})
