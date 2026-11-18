"""wiki 逐期小表的解析（design/gacha_wiki.parse_banners）：不依赖网络，页面是假的。"""
import os

DESIGN = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "design")


def load(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location("t_" + name, os.path.join(DESIGN, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


W = load("gacha_wiki")
IMG = '<img src="https://akatuki.swiki.jp/index.php?plugin=ref&amp;host=akatuki&amp;page=x&amp;src=%s" alt="%s" title="%s" width="260" height="79" />'
PAGE = ("<table>"
        "<tr><td>" + IMG % ("a.jpg", "購入コインガチャ - 2024年01月31日.jpg", "x") + "</td><td>2024年01月31日</td><td>2024年02月07日</td><td><a href='u'>バレンタイン・トワ</a></td></tr>"
        "<tr><td>" + IMG % ("b.jpg", "有償特設ガチャ - 2024年01月17日-b.jpg", "x") + "</td></tr>"
        "<tr><td>" + IMG % ("c.jpg", "★4確定ガチャ - 2016年09月07日2.png", "x") + "</td><td>2016年09月07日</td><td>特販ショップで販売される</td></tr>"
        '<tr><td><img src="https://wikibase.swiki.jp/image/copy.png" width="20" /></td><td>2024年01月31日</td><td>2024年02月07日</td><td>x</td></tr>'
        "</table>")


def test_banner_rows_give_file_dates_and_names_and_skip_alternates_and_icons():
    rows = W.parse_banners(PAGE)
    assert len(rows) == 1                                      # 备选图（没有日期）、日期列不是日期的、不是横幅的小图都不收
    row = rows[0]
    assert row["file"] == "購入コインガチャ - 2024年01月31日.jpg" and row["column"] == "購入コインガチャ"
    assert (row["start"], row["end"], row["names"]) == ("2024-01-31", "2024-02-07", ["バレンタイン・トワ"])
    assert "&amp;" not in row["url"] and row["url"].startswith("https://akatuki.swiki.jp/")


def test_banner_file_names_that_could_leave_the_covers_folder_are_skipped():
    bad = "<table><tr><td>" + IMG % ("e.jpg", "../x - 2024年01月31日.jpg", "x") + "</td><td>2024年01月31日</td><td>2024年02月07日</td><td><a href='u'>A</a></td></tr></table>"
    assert W.parse_banners(bad) == []
