"""繁中文本的挑选规则（design/text_tc.py）。"""
import importlib.util
import os

PATH = os.path.join(os.path.dirname(__file__), "..", "..", "design", "text_tc.py")
spec = importlib.util.spec_from_file_location("text_tc", PATH)
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)


def test_official_text_is_used_only_when_it_still_fits():
    assert T.fit("オーブメント工房", "導力工房") == "導力工房"
    assert T.fit("オーブメント工房", "") is None and T.fit("オーブメント工房", "オーブメント工房") is None
    assert T.fit("[FF9900]HP[-]を回復", "回復HP") is None                                             # 少了颜色码
    assert T.fit("「ここでも１戦交えたから」", "「在這裡打了一仗」") == "「在這裡打了一仗」"               # 对白不比数字


def test_effect_numbers_follow_the_japanese_text():
    assert T.fit("LV3：攻撃力+38%、発生確率+10%", "等級3：攻擊力+19%、機率+5%") == "等級3：攻擊力+38%、機率+10%"
    assert T.fit("LV3：火属性のダメージ+20%、効果2の確率+70%", "等級3：機率+25%") is None                 # 效果改过，不能代
    assert T.fit("LV3：攻撃力+21%、攻撃範囲+1", "等級3：攻擊範圍+1、機率+5%") is None                     # 顺序不同
    assert T.fit("HP+20%回復", "HP+10%回復") is None
    assert T.fit("LV5：DEX-12、攻撃範囲+1", "等級5：範圍+3、DEX-5") is None                               # 单位相同、说的东西换了位置
    assert T.fit("LV5：発生確率+10%", "等級5：ATS/ADF+8%") is None


def test_merge_falls_back_to_other_translations_then_keeps_japanese():
    ja = [{"_id": 1, "_text": "ギルド"}, {"_id": 2, "_text": "ギルド"}, {"_id": 3, "_text": "カプア特急便"}, {"_id": 4, "_text": "まだ無い"}, {"_id": 5, "_text": "市長"}]
    zh = [{"_id": 1, "_text": "公會"}, {"_id": 2, "_text": ""}, {"_id": 4, "_text": "まだ無い"}]
    done, left = T.merge(ja, zh, {"カプア特急便": "卡普亞特快"})
    assert done == {1: "公會", 2: "公會", 3: "卡普亞特快"} and left == {"まだ無い": 4}


def test_reviewed_translations_win_over_the_official_ones():
    ja = [{"_id": 1, "_text": "火曜福袋"}, {"_id": 2, "_text": "ギルド"}]
    zh = [{"_id": 1, "_text": "角色交換券"}, {"_id": 2, "_text": "公會"}]
    done, left = T.merge(ja, zh, {"ギルド": "協會"}, first={"火曜福袋": "週二福袋"})
    assert done == {1: "週二福袋", 2: "公會"} and not left


def test_translation_tables_skip_empty_and_mismatched_rows(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("ja,zh\n,無關的字\nギルド,公會\n[FF0000]赤[-],紅\n空き,\n", encoding="utf-8-sig")
    assert T.read_csv([str(p)]) == {"ギルド": "公會"}


def test_counts_in_plain_text_must_agree():
    assert T.fit("【黒胡椒】を2個、届けよう。", "把5個【黑胡椒】交給他吧。") is None               # 数量改过，官方繁中过期
    assert T.fit("毎日3回まで挑戦できます。", "每日有三次挑戰次數。") == "每日有三次挑戰次數。"      # 写成汉字的也算
    assert T.fit("100,000ミラ", "100000米拉") == "100000米拉"


def test_first_table_may_keep_the_japanese():
    ja, zh = [{"_id": 1, "_text": "東京都"}], [{"_id": 1, "_text": "宜蘭縣"}]
    assert T.merge(ja, zh)[0] == {1: "宜蘭縣"}
    assert T.merge(ja, zh, first={"東京都": "東京都"}) == ({}, {})                            # 没进结果的行，写表时就是日文原文


def test_kanji_only_text_gets_traditional_glyphs():
    ja = [{"_id": 1, "_text": "(1/8) 大乱闘-VIP"}, {"_id": 2, "_text": "剣技"}, {"_id": 3, "_text": ""}, {"_id": 4, "_text": "戦うみっしぃ"}, {"_id": 5, "_text": "市長"}]
    zh = [{"_id": 2, "_text": "剣術"}]
    assert T.merge(ja, zh) == ({1: "(1/8) 大亂鬥-VIP", 2: "劍術"}, {"戦うみっしぃ": 4})
    assert T.traditional("戦う") == "戦う"                                                    # 含假名的是日文


def test_borrowed_translations_get_the_current_numbers():
    ja = [{"_id": 1, "_text": "LV3：ダメージ+38%"}]
    assert T.merge(ja, [], {"LV3：ダメージ+38%": "等級3：傷害+19%"})[0] == {1: "等級3：傷害+38%"}
