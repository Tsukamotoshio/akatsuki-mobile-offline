"""繁中图片的挑选（design/image_tc.py）。"""
import importlib.util
import os

PATH = os.path.join(os.path.dirname(__file__), "..", "..", "design", "image_tc.py")
spec = importlib.util.spec_from_file_location("image_tc", PATH)
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)


def row(i, atlas):
    return {"_id": i, "_atlas": atlas, "_sprite": atlas.rsplit("/", 1)[1]}


def test_only_matching_pictures_that_exist_are_switched():
    card, lost, event, icon = (row(1, "gacha/card_JAPAN/ui_gacha_a"), row(2, "gacha/card_JAPAN/ui_gacha_b"), row(3, "banner_JAPAN/ad_007"),
                               row(4, "dungeon/icon"))
    festival = row(5, "banner_JAPAN/ad_001")
    zhtw = [row(1, "gacha/card_ZHTW/ui_gacha_a"), row(2, "gacha/card_ZHTW/ui_gacha_b"), row(3, "banner_ZHTW/ad_007"), row(4, "ui_commons/main_text")]
    rows, used, missing = I.plan([card, lost, event, icon, festival], zhtw, lambda a: not a.endswith("_b"))
    assert rows == [zhtw[0], lost, event, icon, row(5, "banner_ZHTW/ad_001")]          # 活动不同的横幅、编号另有所指的图标不动
    assert used == {"gacha/card_ZHTW/ui_gacha_a", "banner_ZHTW/ad_001"} and missing == {"gacha/card_ZHTW/ui_gacha_b"}
    assert I.plan(rows, zhtw, lambda a: not a.endswith("_b")) == (rows, used, missing)         # 在换过的表上重跑，结果一样


def test_the_picture_name_comes_from_the_official_table():
    japan, zhtw = [row(1, "gacha/banner_JP/ui_gacha_banner_14")], [{"_id": 9, "_atlas": "gacha/banner_ZHTW/ui_gacha_banner_00", "_sprite": "ui_gacha_banner_null"}]
    want = [{**zhtw[0], "_id": 1}]
    assert I.plan(japan, zhtw, lambda a: True)[0] == want
    assert I.plan([row(1, "gacha/banner_ZHTW/ui_gacha_banner_00")], zhtw, lambda a: True)[0] == want        # 以前换错图名的也改正


def test_event_posters_stay_japanese():
    poster, tc = row(1, "gacha/card_JP/ui_gacha_sc501_01"), row(1, "gacha/card_ZHTW/ui_gacha_sc501_01")
    for before in (poster, tc):          # 第一次换，和修以前换错的
        assert I.plan([before], [tc], lambda a: True) == ([poster], set(), set())


def test_registered_bundles_are_dropped_before_a_rerun():
    ours = I.OURS + "gacha_1.unity3d"
    tree = {"_mappingPathSerializeDic": {"_keys": ["a", "b"], "_values": [ours, "x.unity3d"]},
            "_assetBundleVersionSerializeDic": {"_keys": ["x.unity3d", ours], "_values": [{"_version": 1}, {"_version": 2}]}}
    I.drop_ours(tree)
    assert tree == {"_mappingPathSerializeDic": {"_keys": ["b"], "_values": ["x.unity3d"]},
                    "_assetBundleVersionSerializeDic": {"_keys": ["x.unity3d"], "_values": [{"_version": 1}]}}
