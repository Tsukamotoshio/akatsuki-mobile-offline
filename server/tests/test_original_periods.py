"""原版的开放顺序（services/original_periods）：横幅对卡池组、按日期分期、活动的重叠和开放日。数据是假的。"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import original_periods as O            # noqa: E402


def item(gid, ups, pool=(), day=None, cover=None):
    return {"id": gid, "up_names": list(ups), "pool_names": list(pool or ups), "date": day, "cover": cover}


def banner(start, end, names, column="特設ガチャ", file="x.png"):
    return {"file": file, "column": column, "start": start, "end": end, "names": list(names)}


ITEMS = [item(1, ["レン"], day="2020-01-01"), item(2, ["レン"], day="2020-06-01"), item(3, ["レン"], cover="mine.png"), item(4, ["リーシャ"]), item(5, ["リーシャ"]),
         item(6, ["レン", "リーシャ"]), item(7, [], ["レン"]), item(8, [], ["レン", "リーシャ", "エマ"])]


def ids(b):
    found, missing = O.Matcher(ITEMS).groups_of(b)
    return [it["id"] for it in found], missing


def test_banner_finds_its_own_group_then_the_nearest_date_then_the_newest():
    assert ids(banner("2020-05-20", "2020-05-27", ["レン"])) == ([2], [])
    assert ids(banner("2020-05-20", "2020-05-27", ["レン"], file="mine.png")) == ([3], [])
    assert ids(banner("2020-05-20", "2020-05-27", ["リーシャ"])) == ([5], [])


def test_banner_with_several_ups_uses_the_joint_group_or_one_group_each():
    assert ids(banner("2020-05-20", "2020-05-27", ["リーシャ", "レン"])) == ([6], [])
    assert ids(banner("2020-05-20", "2020-05-27", ["レン", "エマ", "リーシャ"])) == ([6], ["エマ"])                    # 双 UP 组先盖住两个名字
    assert ids(banner("2020-05-20", "2020-05-27", ["レン", "エマ"])) == ([2], ["エマ"])
    assert ids(banner("2020-05-20", "2020-05-27", [])) == ([], [])


def test_box_banner_never_opens_the_pickup_pool_of_the_same_role():
    assert ids(banner("2020-05-20", "2020-05-27", ["レン"], "BOX支援ガチャ")) == ([7], [])
    assert ids(banner("2020-05-20", "2020-05-27", ["リーシャ"], "BOX支援ガチャ")) == ([], ["リーシャ" + O.BOX_MARK])


def test_banner_without_a_pickup_group_uses_the_group_whose_only_top_prize_it_is():
    items = [item(1, [], ["エマ"]), item(2, [], ["エマ", "レン"])]
    found, missing = O.Matcher(items).groups_of(banner("2020-05-20", "2020-05-27", ["エマ", "レン"]))
    assert [it["id"] for it in found] == [1] and missing == ["レン"]


def test_periods_hold_everything_open_at_the_time_and_skip_empty_ones():
    banners = [banner("2020-05-06", "2020-05-20", ["レン"]), banner("2020-05-13", "2020-05-20", ["リーシャ"]), banner("2020-05-20", "2020-05-27", ["エマ"]),
               banner("2020-05-27", "2019-05-27", ["レン"]), banner("2020-06-03", "2020-06-10", ["リーシャ"])]                    # 倒数第二张的结束日写错了
    acts = [{"start": "2020-05-15", "end": "2020-05-20", "name": "a"}, {"start": "", "end": "", "name": "没有日期"}]
    got = O.build(ITEMS, banners, acts)
    assert [(p["start"], p["end"], [it["id"] for it in p["pools"]], [a["name"] for a in p["activities"]]) for p in got] == [
        ("2020-05-06", "2020-05-13", [2], []), ("2020-05-13", "2020-05-20", [2, 5], ["a"]),
        ("2020-05-27", "2020-06-03", [2], []), ("2020-06-03", "2020-06-10", [5], [])]


def test_without_banners_events_make_the_periods():
    acts = [{"start": "2020-05-15", "end": "2020-06-20", "name": "a"}, {"start": "2020-06-01", "end": "2020-06-08", "name": "b"}]
    assert [(p["start"], p["end"], [a["name"] for a in p["activities"]]) for p in O.build(ITEMS, [], acts)] == [
        ("2020-05-15", "2020-06-01", ["a"]), ("2020-06-01", "2020-06-20", ["a", "b"])]
    assert O.build(ITEMS, [], []) == []


def test_open_day_keeps_the_days_already_passed():
    today = date(2026, 12, 24)
    assert O.open_day("2020-05-10", "2020-05-13", today) == "2026-12-21"
    assert O.open_day("2020-05-15", "2020-05-13", today) == "2026-12-24"
