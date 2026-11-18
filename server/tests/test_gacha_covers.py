"""历史卡池封面（design/gacha_covers）里不依赖图像库和 UnityPy 的部分：配对、sprite 行、命名。"""
import os

DESIGN = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "design")


def load(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location("t_" + name, os.path.join(DESIGN, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


G = load("gacha_covers")
BANNERS = [{"file": "a.jpg", "url": "u/a"}, {"file": "b.jpg", "url": "u/b"}]


def test_plan_pairs_groups_with_their_banners_in_group_order():
    items = [{"id": 30440, "cover": "b.jpg"}, {"id": 30100, "cover": "a.jpg"}, {"id": 30300, "cover": None}]
    assert [(g, b["file"]) for g, b in G.plan(items, BANNERS)] == [(30100, "a.jpg"), (30440, "b.jpg")]            # 没配上的不要，按组号排


def test_sprite_rows_use_one_id_range_and_point_at_the_banner_atlas_of_the_same_name():
    rows = G.sprite_rows([(30100, BANNERS[0]), (30440, BANNERS[1])])
    assert rows["boxes"] == {30100: G.history.COVER_SPRITE + 100, 30440: G.history.COVER_SPRITE + 440}
    assert rows["sprites"][1] == {"_atlas": "gacha/banner_JP/ui_gacha_banner_h30440", "_sprite": "ui_gacha_banner_h30440", "_id": G.history.COVER_SPRITE + 440}
    assert all(G.history.COVER_SPRITE <= i < G.history.COVER_SPRITE + G.history.COVER_SPAN for i in rows["boxes"].values())
    assert G.cover_name(30440) == "ui_gacha_banner_h30440"


def test_history_rows_give_covered_groups_their_own_cover_and_the_rest_the_placeholder():
    H = G.history
    gacha = [{"_id": 1, "_gachaGroupId": 30100, "_gachaRarity": 5, "_role": [501], "_roleRatio": [1]}, {"_id": 2, "_gachaGroupId": 30200, "_gachaRarity": 5, "_role": [502], "_roleRatio": [1]}]
    template = {"_id": 0, "_order": 0, "_gachaGroupId": 0, "_gachaTarget": [0] * 5, "_gachaTargetPic": [0] * 5, "_gachaTargetInfo": [0] * 5, "_startTime": "", "_endTime": ""}
    rows = {r["_id"]: r for r in H.history_rows(gacha, [], template, {30100: 1110100})}
    assert rows[30100]["_boxCover"] == 1110100 and rows[30200]["_boxCover"] == H.COVER


def test_drop_registered_removes_only_our_entries_and_keeps_lists_parallel():
    dic = {"_keys": ["a/x", "ngui/atlases/gacha/banner_JP/ui_gacha_banner_h30100.prefab", "b/y"], "_values": [1, 2, 3]}
    G.drop_registered(dic, G.HOLDER_DIR + "ui_gacha_banner_h")
    assert dic == {"_keys": ["a/x", "b/y"], "_values": [1, 3]}
