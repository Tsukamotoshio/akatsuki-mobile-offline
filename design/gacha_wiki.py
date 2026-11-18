"""手游 wiki「期間限定ガチャ一覧」的逐周总表 → JSON，给 services/gacha_catalog 核对历史卡池用。

总表（https://akatuki.swiki.jp/ 的「期間限定ガチャ一覧」）按年分表，每周一行，栏目有 購入コインガチャ / イベント支援ガチャ / 月末支援ガチャ / 特設ガチャ /
FES記念ガチャ / 90BOX / 70BOX / 120BOX(200BOX) / イベント，每格是当期 UP 角色的链接（名字后面带「(再)」是复刻）。
2016-08 到 2024-02，约 390 周。只发一次请求，下载下来的 HTML 存在 --html 指定的文件里，重跑解析不用再下载。
输出 {"date", "pools": {栏目: [角色名…]}} 的列表（名字去掉了 (再)，复刻信息不要，核对只看谁当过 UP）。
同一页下面每个栏目还有逐期的小表：每期一张卡池横幅（游戏里的封面，转载自游戏本体）、起止日期和 UP 角色，另存为 gacha_banners.json
（{"file", "url", "column", "start", "end", "names"}；一期有几张图的，名字是 -a / -b 这样的后缀的是备选图，没有日期和名字，不收）。

用法：python tools/jp_mobile/design/gacha_wiki.py [--html wiki.html] [--out data/gacha_wiki.json] [--no-fetch]
"""
import argparse
import html
import json
import os
import re
import urllib.request

URL = "https://akatuki.swiki.jp/index.php?%E6%9C%9F%E9%96%93%E9%99%90%E5%AE%9A%E3%82%AC%E3%83%81%E3%83%A3%E4%B8%80%E8%A6%A7"
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "gacha_wiki.json")


def _text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def _names(cell):
    names = [_text(m) for m in re.findall(r"<a [^>]*>(.*?)</a>", cell, re.S)]
    names = [n for n in names if n] or ([_text(cell)] if _text(cell) else [])
    return [re.sub(r"[（(]再[）)]", "", n).strip() for n in names]


def parse(raw):
    rows = []
    for table in re.findall(r"<table.*?</table>", raw, re.S):
        header = None
        for tr in re.findall(r"<tr.*?</tr>", table, re.S):
            cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)
            texts = [_text(c) for c in cells]
            if texts and texts[0] == "年代":
                header = texts
            elif header and texts and re.fullmatch(r"\d{4}-\d{2}-\d{2}", texts[0]):
                pools = {h: _names(c) for h, c in zip(header[1:], cells[1:]) if _text(c)}
                rows.append({"date": texts[0], "pools": pools})
    return rows


def _date(text):
    m = re.fullmatch(r"(\d{4})年(\d{2})月(\d{2})日", text)
    return "%s-%s-%s" % m.groups() if m else None


def parse_banners(raw):
    """逐期的小表：每行 [横幅图 | 开始日 | 结束日 | UP 角色]。图的文件名是「<栏目> - <开始日>.jpg」，图的原始尺寸是页面上显示的两倍（520 x 158）。"""
    out = []
    for tr in re.findall(r"<tr.*?</tr>", raw, re.S):
        img = re.search(r'<img src="(https://akatuki\.swiki\.jp/index\.php\?plugin=ref[^"]+)" alt="([^"]*)"[^>]*width="(\d+)"', tr)
        if not img or img.group(3) not in ("259", "260"):
            continue
        cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)
        start, end = _date(_text(cells[1])) if len(cells) > 3 else None, _date(_text(cells[2])) if len(cells) > 3 else None
        if not start:
            continue
        file = html.unescape(img.group(2))
        if re.search(r'[\\/:*?"<>|]|\.\.', file):                    # 文件名要能直接当本地文件名用（页面被改了也不能写到目录外面）
            continue
        out.append({"file": file, "url": html.unescape(img.group(1)), "column": file.split(" - ")[0], "start": start, "end": end, "names": _names(cells[3])})
    return out


def main():
    ap = argparse.ArgumentParser(description="wiki 卡池总表")
    ap.add_argument("--html", default=os.path.join(os.path.dirname(DEFAULT_OUT), "gacha_wiki.html"))
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--banners-out", default=os.path.join(os.path.dirname(DEFAULT_OUT), "gacha_banners.json"))
    ap.add_argument("--no-fetch", action="store_true", help="用已有的 HTML，不下载")
    a = ap.parse_args()
    if not a.no_fetch or not os.path.exists(a.html):
        req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=90) as resp, open(a.html, "wb") as f:
            f.write(resp.read())
    with open(a.html, encoding="utf-8", errors="ignore") as f:
        raw = f.read()
    rows, banners = parse(raw), parse_banners(raw)
    for path, data in ((a.out, rows), (a.banners_out, banners)):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("%d 周，%d 个栏目格 → %s；%d 张横幅 → %s" % (len(rows), sum(len(r["pools"]) for r in rows), a.out, len(banners), a.banners_out))


if __name__ == "__main__":
    main()
