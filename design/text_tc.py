"""繁中文本：补全手游自带的繁中表（text_zh、avg_role_zh）。客户端切到繁中（patch_apk.py --lang zh）后读这两张表，日文表不动；
商城表（mall_JAPAN）的名称、说明没有分语言，直接换成译文。

官方繁中停在台服停运时的版本，日服后来改过、加过的行它没有或者对不上，所以逐行挑，都不行就填日文：
  1. --first 的译文表（列 ja、zh）：编号被日服重用、官方繁中说的是另一件东西的句子，和只有手游才有的句子；
  2. 官方繁中：不空、不含假名，格式码（颜色、{N}）和日文一致，数字一致（写成汉字的也算）；效果说明（带 +N、N%、级数）连单位一起比——
     「LVn：…」一类两边逐个子句说的东西（STR、範圍、機率……）和单位都对得上的，把日文的数字代进去，其余视为过期；对白里的数字写法两边本来就不同，不比；
  3. 同一句日文在别的译文表（--csv）或本表别的行有译文的，用它。
服务器读的是 data/design/ 里导出的日文 JSON（战斗规则从日文说明里读），这个工具不碰。

用法：python tools/jp_mobile/design/text_tc.py --bundles <现在在用的 design_bin_1_*、design_bin_2_* 所在目录> --out <输出目录>
        --first tools/loc_tc/manual/mobile_text_manual.csv [--csv loc/text_tc.csv …] [--names loc/avg_role_tc.csv] [--todo 还没有译文的.csv]
在补全过的包上重跑时，上次填进去的译文会当成官方繁中；改过 --csv 的译文表要从没补全过的包重来。包不进仓库。
"""
import argparse
import csv
import glob
import json
import os
import re
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
MALL, MALL_COLUMNS = "mall_JAPAN", ("_name", "_desc", "_tag_text")
KANA = re.compile("[ぁ-んァ-ヶ]")
CODE = re.compile(r"\[[0-9a-fA-F]{6}\]|\[-\]|\{\d+\}|\[/?[bius]\]|<[^>]+>")
NUMBER = re.compile(r"(\d+(?:\.\d+)?)(\s*[%％]?)")
EFFECT = re.compile(r"[+\-×x]\s*\d|\d\s*%|LV\d|\dターン|\d級")
TALK = re.compile(r"^\s*(?:\[[0-9a-fA-F]{6}\])?[「（『]")
CLAUSE = re.compile(r"([\n、。，,：:])")
KANJI = {**{c: str(i) for i, c in enumerate("〇一二三四五六七八九")}, "两": "2", "兩": "2", "雙": "2", "十": "10", "百": "100"}
# 数字说的是什么：日文、繁中写法不同的先统一，再看子句里有哪几个
SAME = (("範囲", "範圍"), ("遅延", "延遲"), ("確率", "機率"), ("ダメージ", "傷害"), ("クリティカル", "爆擊"), ("攻撃", "攻擊"), ("回復", "恢復"), ("耐性", "抗性"), ("ターン", "回合"))
TOPIC = re.compile("[A-Z]{2,3}|" + "|".join(zh for _, zh in SAME))


def _numbers(text):
    return [(n, unit.strip()) for n, unit in NUMBER.findall(unicodedata.normalize("NFKC", CODE.sub("", text)))]


def _count(text):
    """(写成阿拉伯数字的, 连汉字数字一起)"""
    text = unicodedata.normalize("NFKC", re.sub(r"(?<=\d),(?=\d{3})", "", CODE.sub("", text)))
    digits = set(re.findall(r"\d+", text))
    return digits, digits | {n for c, n in KANJI.items() if c in text}


def _clauses(text):
    """每个带数字的子句：(说的是什么, 各数的单位, 各数)"""
    out = []
    for c in CLAUSE.split(unicodedata.normalize("NFKC", CODE.sub("", text)))[::2]:
        found = _numbers(c)
        for ja, zh in SAME:
            c = c.replace(ja, zh)
        if found:
            out.append((tuple(sorted(set(TOPIC.findall(c)) - {"LV"})), tuple(u for _, u in found), [n for n, _ in found]))
    return out


def fit(ja, zh):
    """官方繁中能不能用在现在的日文上 → 译文，或 None。"""
    if not (zh or "").strip() or KANA.search(zh) or sorted(CODE.findall(ja)) != sorted(CODE.findall(zh)):
        return None
    if TALK.match(ja):
        return zh
    if not EFFECT.search(unicodedata.normalize("NFKC", ja)):
        (mine, mine_all), (theirs, theirs_all) = _count(ja), _count(zh)
        return zh if mine <= theirs_all and theirs <= mine_all else None
    mine, theirs = _numbers(ja), _numbers(zh)
    if sorted(mine) == sorted(theirs):
        return zh
    if CODE.search(ja) or not ja.startswith("LV") or [c[:2] for c in _clauses(ja)] != [c[:2] for c in _clauses(zh)]:
        return None
    new = iter(n for n, _ in mine)
    return NUMBER.sub(lambda m: next(new) + m[2], unicodedata.normalize("NFKC", zh)).replace(":", "：").replace(",", "，")


def merge(ja_rows, zh_rows, extra=None, column="_text", first=None):
    """→ ({id: 译文}, 还没有译文的 {日文: 第一个 id})。first / extra：{日文: 译文}，比官方繁中优先 / 官方没有时用。"""
    first, extra, zh_by_id = first or {}, extra or {}, {r["_id"]: r[column] for r in zh_rows}
    out, spare, left = {}, {}, {}
    for r in ja_rows:
        ja = r[column]
        if ja in first:
            text = first[ja]
        elif not ja.strip() or not KANA.search(ja):
            text = zh_by_id.get(r["_id"]) if ja.strip() else None
            text = text and fit(ja, text)
        else:
            text = fit(ja, zh_by_id.get(r["_id"]))
        if text and text != ja:
            out[r["_id"]] = text
            spare.setdefault(ja, text)
    for r in ja_rows:
        ja = r[column]
        if r["_id"] in out or not KANA.search(ja):
            continue
        text = extra.get(ja) or spare.get(ja)
        if text:
            out[r["_id"]] = text
        else:
            left.setdefault(ja, r["_id"])
    return out, left


def read_csv(paths):
    """译文表 → {日文: 译文}；格式码和日文不一致的行不能用，打印出来。"""
    out = {}
    for path in paths:
        with open(path, encoding="utf-8-sig", newline="") as f:
            for n, r in enumerate(csv.DictReader(f), 2):
                if not r["ja"].strip() or not (r.get("zh") or "").strip():
                    continue
                if sorted(CODE.findall(r["ja"])) == sorted(CODE.findall(r["zh"])):
                    out.setdefault(r["ja"], r["zh"])
                else:
                    print("格式码不一致，不用：%s 第 %d 行 %s" % (os.path.basename(path), n, r["ja"][:40].replace("\n", " ")))
    return out


def _sibling(name):
    """同目录的 export.py / pack.py（不按包导入，原因见 mall_charge.py）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("text_tc_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tables(bundle, names, schema):
    import UnityPy
    export, out = _sibling("export"), {}
    for o in UnityPy.load(bundle).objects:
        if o.type.name == "TextAsset":
            a = o.read()
            if a.m_Name in names:
                raw = a.m_Script.encode("utf-8", "surrogateescape") if isinstance(a.m_Script, str) else bytes(a.m_Script)
                out[a.m_Name] = export.read_table(raw, schema[a.m_Name])
    return out


def build(bundles, out_dir, texts=(), names=(), todo=None, first=()):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    report = {}
    for number, base, column, paths in ((2, "text", "_text", texts), (1, "avg_role", "_roleName", names)):
        found = glob.glob(os.path.join(bundles, "design_bin_%d_*.unity3d" % number))
        if len(found) != 1:
            raise FileNotFoundError("%s 里要有一个 design_bin_%d_*.unity3d" % (bundles, number))
        tables = _tables(found[0], (base + "_jp", base + "_zh", MALL), schema)
        rows = tables[base + "_jp"]
        done, left = merge(rows, tables[base + "_zh"], read_csv(paths), column, read_csv(first))
        filled = {r["_id"]: r for r in tables[base + "_zh"]}
        filled.update((r["_id"], {**r, column: done.get(r["_id"], r[column])}) for r in rows)
        changed = {base + "_zh": [filled[i] for i in sorted(filled)]}
        if MALL in tables:
            # 商城表没有按语言分的副本，名称和说明直接写在表里
            words = {**read_csv(texts), **read_csv(first)}
            changed[MALL] = [{**r, **{c: words.get(r[c], r[c]) for c in MALL_COLUMNS}} for r in tables[MALL]]
        _sibling("pack").patch_bundle(found[0], os.path.join(out_dir, os.path.basename(found[0])), changed)
        report[base] = (len(done), left)
    if todo:
        with open(todo, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(("table", "id", "ja", "zh"))
            w.writerows((base, i, ja, "") for base, (_, left) in report.items() for ja, i in left.items())
    return report


def main():
    ap = argparse.ArgumentParser(description="补全繁中文本表")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--first", nargs="*", default=[], help="比官方繁中优先的译文表（列 ja、zh）")
    ap.add_argument("--csv", nargs="*", default=[], help="官方繁中没有时用的译文表，前面的优先")
    ap.add_argument("--names", nargs="*", default=[], help="人名译文表（列 ja、zh）")
    ap.add_argument("--todo", help="还没有译文的写进这个 CSV")
    a = ap.parse_args()
    for base, (done, left) in build(a.bundles, a.out, a.csv, a.names, a.todo, a.first).items():
        print("%s：换成繁中 %d 行，还没有译文 %d 句" % (base, done, len(left)))


if __name__ == "__main__":
    main()
