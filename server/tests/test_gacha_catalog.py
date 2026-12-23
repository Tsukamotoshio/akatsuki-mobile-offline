"""历史卡池目录（services/gacha_catalog）：名字对法、核对状态、日期对应、合并和筛选。不依赖游戏数据，表是假的。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import gacha_catalog as C                    # noqa: E402

NAMES = {1: "フィー・クラウゼル", 2: "《神速》のデュバリィ", 3: "バレンタイン・アネラス", 4: "《緋》のローゼリア", 5: "ミリアム・オライオン", 6: "トワ・ハーシェル",
         7: "リィン・シュバルツァー", 8: "ユウナ・クロフォード", 9: "アリサ・ラインフォルト", 10: "エマ・ミルスティン", 11: "水着・クレア", 12: "未実装・ロナード"}
ROLES = {rid: {"_modelInfo": rid, "_element": 1 + rid % 7, "_class": 1 + rid % 6} for rid in NAMES}


class Design:
    def __init__(self, rows):
        self.rows = rows

    def table(self, name):
        return {i: r for i, r in enumerate(self.rows)} if name == "gacha" else {}

    def row(self, name, rid):
        if name == "role":
            return ROLES.get(rid)
        if name == "role_model_info":
            return {"_name": rid}
        if name == "text":
            return {"_text": NAMES[rid]} if rid in NAMES else None


def row(group, rarity, roles, ratios=None):
    return {"_gachaGroupId": group, "_gachaRarity": rarity, "_role": roles, "_roleRatio": ratios or [1] * len(roles)}


ROWS = [row(30100, 5, [3, 1], [5, 1]), row(30101, 5, [3, 1], [5, 1]), row(30102, 5, [3, 1], [5, 1]),             # 同一个 UP（アネラス）三个组
        row(30110, 5, [2, 4, 6], [3, 3, 1]),                                                                          # 两个 UP：デュバリィ + ローゼリア
        row(30120, 5, [12, 1], [4, 1]),                                                                         # 没有人当过 UP 的角色
        row(30130, 5, [5, 6, 7], [1, 1, 1]),                                                                    # 整池等权重
        row(30140, 5, list(range(1, 12)), [4] * 6 + [1] * 5),                                                  # 6 个同权重的 UP：宽池
        row(29999, 5, [1]), row(30150, 5, [0, 0])]                                                              # 编号太小、没有角色
WIKI = [{"date": "2019-02-06", "pools": {"特設ガチャ": ["バレンタイン・アネラス"], "イベント支援ガチャ": ["フィー"]}},
        {"date": "2020-02-12", "pools": {"特設ガチャ": ["バレンタイン・アネラス", "デュバリィ"]}},
        {"date": "2021-02-10", "pools": {"購入コインガチャ": ["バレンタイン・アネラス"], "FES記念ガチャ": ["緋のローゼリア", "デュバリィ"]}}]


def test_same_name_handles_prefixes_titles_and_rerun_marks():
    assert C.same_name("フィー・クラウゼル", "フィー") and C.same_name("《神速》のデュバリィ", "デュバリィ") and C.same_name("《緋》のローゼリア", "緋のローゼリア（再）")
    assert C.same_name("バレンタイン・アネラス", "バレンタイン・アネラス(再)") and not C.same_name("バレンタイン・アネラス", "アリサ") and not C.same_name("リィン・シュバルツァー", "リィ")
    assert C.same_name("ヴィクター・S・アルゼイド(LE)", "ヴィクター・S・アルゼイド") and C.same_name("《銀》", "《銀》")
    assert not C.same_name("水着・クレア", "クレア") and not C.same_name("まじかる・アリサ", "アリサ") and not C.same_name("晴着・アリサ", "アリサ・ラインフォルト")      # 裸名指本体，不是衣装变体


def test_build_classifies_groups_and_gives_dates_in_order():
    items = {i["id"]: i for i in C.build(Design(ROWS), WIKI)}
    assert sorted(items) == [30100, 30101, 30102, 30110, 30120, 30130, 30140]                   # 太小的和没角色的被跳过
    assert items[30100]["kind"] == "single_up" and items[30100]["up_names"] == ["バレンタイン・アネラス"] and items[30100]["status"] == "full"
    assert [items[i]["date"] for i in (30100, 30101, 30102)] == ["2019-02-06", "2020-02-12", "2021-02-10"] and not items[30102]["extra"]
    assert items[30110]["kind"] == "multi_up" and items[30110]["status"] == "full" and items[30110]["date"] == "2021-02-10"       # 两个 UP 同一期
    assert items[30120]["status"] == "none" and items[30120]["date"] is None                      # 总表里没有人当过这个 UP
    assert items[30130]["kind"] == "no_up" and items[30130]["status"] == "unverifiable" and items[30140]["status"] == "wide"


def test_groups_outnumbering_the_wiki_weeks_are_marked_extra():
    more = ROWS + [row(30103, 5, [3, 1], [5, 1])]
    items = {i["id"]: i for i in C.build(Design(more), WIKI)}
    assert [items[i]["extra"] for i in (30100, 30101, 30102, 30103)] == [False, False, False, True] and items[30103]["date"] is None


def test_box_banners_only_go_to_groups_without_a_pickup():
    def group(gid, ups):
        return {"id": gid, "up_names": ups, "pool_names": ["レン"], "date": "2020-01-01" if ups else None, "cover": None}
    box, up = ({"file": f, "column": c, "start": "2020-01-01", "names": ["レン"]} for f, c in (("box.png", "BOX支援ガチャ"), ("up.png", "特設ガチャ")))
    items = [group(1, ["レン"]), group(2, [])]
    C.assign_covers(items, [box, up])
    assert [it["cover"] for it in items] == ["up.png", "box.png"]
    alone = [group(1, ["レン"])]
    C.assign_covers(alone, [box])
    assert alone[0]["cover"] is None


def test_dedupe_keeps_the_newest_group_and_filter_combines_conditions():
    items = C.build(Design(ROWS), WIKI)
    merged = {i["id"]: i for i in C.dedupe(items)}
    assert sorted(merged) == [30102, 30110, 30120, 30130, 30140] and merged[30102]["merged"] == [30100, 30101]
    assert [i["id"] for i in C.filter_items(items, name="アネラス")] == [30100, 30101, 30102, 30140]                 # 宽池的 UP 里也有
    assert [i["id"] for i in C.filter_items(items, name="アネラス", id_min=30101, id_max=30102)] == [30101, 30102]
    assert [i["id"] for i in C.filter_items(items, status="none,wide")] == [30120, 30140]
    assert [i["id"] for i in C.filter_items(items, kind="multi_up")] == [30110, 30140]
    assert [i["id"] for i in C.filter_items(items, element=ROLES[3]["_element"], klass=ROLES[3]["_class"], hide_extra=True)] == [30100, 30101, 30102]


def test_event_column_matches_are_marked_event_and_uniform_pools_are_never_verified():
    wiki = [{"date": "2019-08-28", "pools": {"イベント": ["バレンタイン・アネラス"]}}, {"date": "2019-09-04", "pools": {"特設ガチャ": ["ミリアム", "トワ", "リィン"]}}]
    items = {i["id"]: i for i in C.build(Design(ROWS), wiki)}
    assert items[30100]["status"] == "event" and items[30100]["date"] == "2019-08-28"
    assert items[30130]["status"] == "unverifiable" and items[30130]["date"] is None             # 三个名字都在池里，但整池等权重不下结论


def test_without_wiki_rows_nothing_can_be_verified():
    assert {i["status"] for i in C.build(Design(ROWS))} == {"unverifiable"}


def banner(day, names, file=None):
    return {"file": file or "b%s.jpg" % day, "url": "http://x/" + day, "column": "特設ガチャ", "start": day, "end": day, "names": names}


def test_covers_follow_date_and_names_and_each_banner_goes_to_one_group():
    banners = [banner("2019-02-06", ["バレンタイン・アネラス"]), banner("2020-02-14", ["バレンタイン・アネラス"]), banner("2021-02-10", ["バレンタイン・アネラス"], "late.jpg"),
               banner("2021-02-10", ["デュバリィ", "緋のローゼリア"], "duo.jpg"), banner("2021-03-20", ["バレンタイン・アネラス"], "far.jpg")]
    items = {i["id"]: i for i in C.build(Design(ROWS), WIKI, banners)}
    assert [items[i]["cover"] for i in (30100, 30101, 30102)] == ["b2019-02-06.jpg", "b2020-02-14.jpg", "late.jpg"]          # 日期差 ≤ 7 天；差 2 天的也算
    assert items[30110]["cover"] == "duo.jpg"                                                                              # 两个 UP 都在横幅上
    assert [items[i]["cover"] for i in (30120, 30130, 30140)] == ["group_30120.jpg", "group_30130.jpg", "group_30140.jpg"]  # 没有同样角色的横幅：拼一张
    assert items[30110]["cast"] == items[30110]["up"] and items[30130]["cast"]                                              # 画 UP；没有 UP 画池里最高稀有度的
    assert not any(i["cover"] == "far.jpg" for i in items.values())                                                        # 差一个月的不配


def test_covers_need_half_of_the_names_and_prefer_one_banner_per_group():
    names = ["バレンタイン・アネラス", "デュバリィ", "緋のローゼリア"]
    items = [{"id": 1, "up_names": names, "date": "2021-02-10", "cover": None}, {"id": 2, "up_names": names[:1], "date": "2021-02-10", "cover": None}]
    C.assign_covers(items, [banner("2021-02-10", names[:1], "one.jpg")])                                                   # 1/3 对上：不配；单 UP 全对上：配
    assert items[0]["cover"] is None and items[1]["cover"] == "one.jpg"
    items[1]["cover"] = None
    C.assign_covers(items + [{"id": 3, "up_names": names[:1], "date": "2021-02-11", "cover": None}], [banner("2021-02-10", names[:1], "one.jpg")])
    assert items[1]["cover"] == "one.jpg"                                                                                  # 日期差小的先配


def test_groups_left_over_share_the_banner_of_the_same_characters():
    rerun = {"id": 2, "up_names": ["デュバリィ"], "pool_names": [], "date": "2022-05-01", "cover": None}
    lone = {"id": 3, "up_names": [], "pool_names": ["緋のローゼリア"], "date": None, "cover": None}
    pair = {"id": 4, "up_names": ["デュバリィ", "緋のローゼリア"], "pool_names": [], "date": None, "cover": None}
    C.assign_covers([rerun, lone, pair], [banner("2020-01-01", ["デュバリィ"], "old.jpg"), banner("2021-12-01", ["デュバリィ"], "near.jpg"),
                                          dict(banner("2021-01-01", ["緋のローゼリア"], "lone.jpg"), column="BOX支援ガチャ")])
    assert (rerun["cover"], lone["cover"], pair["cover"]) == ("near.jpg", "lone.jpg", None)                                  # 角色要一个不差


def test_a_pickup_group_is_not_dated_by_the_box_run_of_the_same_character():
    entries = [{"date": "2017-10-05", "column": "70BOX", "names": ["レン"]}, {"date": "2017-12-20", "column": "特設ガチャ", "names": ["レン"]}]
    assert C.verify(["レン"], False, entries) == ("full", [1])
    assert C.verify(["レン"], False, entries[:1]) == ("none", [])
