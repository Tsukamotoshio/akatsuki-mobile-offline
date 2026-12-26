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


def test_plan_paints_groups_without_a_banner():
    assert G.plan([{"id": 30100, "cover": "group_30100.jpg", "cast": [501, 502]}], BANNERS) == [(30100, {"file": "group_30100.jpg", "cast": [501, 502]})]


def test_painted_covers_are_split_evenly_and_keep_the_card_proportions():
    assert G.slices(1) == [(0, 420)] and G.slices(5)[-1] == (336, 420) and G.slices(4)[1] == (105, 210)
    for count in range(1, 6):
        for left, right in G.slices(count):
            x0, y0, x1, y1 = G.window(right - left)
            assert G.CARD[0] <= x0 < x1 <= G.CARD[2] and y0 == G.CARD[1] and y1 <= G.CARD[3]
            assert abs((x1 - x0) / (y1 - y0) - (right - left) / G.SIZE[1]) < 0.02


def test_sprite_rows_use_one_id_range_and_point_at_the_banner_atlas_of_the_same_name():
    rows = G.sprite_rows([(30100, BANNERS[0]), (30440, BANNERS[1])])
    assert rows["boxes"] == {30100: G.history.COVER_SPRITE + 100, 30440: G.history.COVER_SPRITE + 440}
    assert rows["sprites"][1] == {"_atlas": "gacha/banner_JP/ui_gacha_banner_h30440", "_sprite": "ui_gacha_banner_h30440", "_id": G.history.COVER_SPRITE + 440}
    assert all(G.history.COVER_SPRITE <= i < G.history.COVER_SPRITE + G.history.COVER_SPAN for i in rows["boxes"].values())
    assert G.cover_name(30440) == "ui_gacha_banner_h30440"


def test_history_rows_give_covered_groups_their_own_cover_and_the_rest_the_placeholder():
    H = G.history
    gacha = [{"_id": 1, "_gachaGroupId": 30100, "_gachaRarity": 5, "_role": [501], "_roleRatio": [1], "_roleNumber": [1]}, {"_id": 2, "_gachaGroupId": 30200, "_gachaRarity": 5, "_role": [502], "_roleRatio": [1], "_roleNumber": [1]}]
    template = {"_id": 0, "_order": 0, "_gachaGroupId": 0, "_gachaTarget": [0] * 5, "_gachaTargetPic": [0] * 5, "_gachaTargetInfo": [0] * 5, "_startTime": "", "_endTime": ""}
    rows = {r["_id"]: r for r in H.history_rows(gacha, [], template, {30100: 1110100})}
    assert rows[30100]["_boxCover"] == 1110100 and rows[30200]["_boxCover"] == H.COVER


def test_drop_registered_removes_only_our_entries_and_keeps_lists_parallel():
    dic = {"_keys": ["a/x", "ngui/atlases/gacha/banner_JP/ui_gacha_banner_h30100.prefab", "b/y"], "_values": [1, 2, 3]}
    G.drop_registered(dic, G.HOLDER_DIR + "ui_gacha_banner_h")
    assert dic == {"_keys": ["a/x", "b/y"], "_values": [1, 3]}


def test_incomplete_casts_do_not_replace_a_cover_painted_before(tmp_path, monkeypatch, capsys):
    class Cards:
        image = {1: "a", 2: "b"}.get

    class Painted:
        def __init__(self, images):
            self.images = images

        def save(self, path, **_):
            with open(path, "w") as f:
                f.write("+".join(self.images))

    monkeypatch.setattr(G, "paint", Painted)
    (tmp_path / "old.jpg").write_text("whole")
    (tmp_path / "gone.jpg").write_text("whole")
    chosen = [(n, {"file": file, "cast": cast}) for n, file, cast in ((1, "full.jpg", [1, 2]), (2, "old.jpg", [1, 9]), (3, "gone.jpg", [9]), (4, "part.jpg", [1, 9]), (5, "none.jpg", [9]))]
    assert [g for g, _ in G.paint_missing([*chosen, (6, {"file": "wiki.jpg", "url": "u"})], Cards, str(tmp_path))] == [1, 2, 3, 4, 6]
    assert {p.name: p.read_text() for p in tmp_path.iterdir()} == {"full.jpg": "a+b", "old.jpg": "whole", "gone.jpg": "whole", "part.jpg": "a"}
    assert "[2, 3, 4, 5]" in capsys.readouterr().out


def test_bundle_versions_only_grow():
    versions = {"_keys": ["a", "b"], "_values": [{"_version": 100}, {"_version": 900}]}
    assert [G.next_version(versions, key, 500.7) for key in "abc"] == [500, 901, 500]


def test_chinese_banners_go_to_groups_with_the_same_role_and_kind():
    T = load("covers_tc")
    items = [{"id": 1, "up_names": ["新選組・リィン"], "pool_names": ["新選組・リィン", "x"]}, {"id": 2, "up_names": [], "pool_names": ["新選組・リィン"]},
             {"id": 3, "up_names": [], "pool_names": ["ヨシュア・ブライト"]}, {"id": 4, "up_names": ["ヨシュア・ブライト"], "pool_names": ["ヨシュア・ブライト"]},
             {"id": 5, "up_names": ["新選組・リィン", "x"], "pool_names": ["新選組・リィン", "x"]}]
    assert T.plan(items) == {1: ("gacha_2", "04"), 3: ("gacha_2", "205")}
