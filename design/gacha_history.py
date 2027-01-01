"""历史卡池补回：终版 gacha_box 只剩 27 行，但 gacha 表里还有 400 多个活动组（谁、几星、权重、UP 标记都在），丢的是卡池行本身。
这里按组自动补出卡池行，写进 gacha_box_JAPAN（客户端和服务器都把基础表和 _JAPAN 叠加表合并着读）。

补出来的行（自定，原版的数值已无从查证，依据和做法见本地 docs/mobile/03-开发计划.md 5.2.4、手册 4e-4）：
  - 卡池号 = 组号（组号已被现有卡池占用的不补；只有收月度券的那个除外，见 BC_BOX）；_gachaType 2、概率池（_boxType 1）；
  - 概率：★5 5% / ★4 13% / ★3 82%（终版常规活动池 500 / 1300 / 8200）；组里有 ★6 的用 30096 那样的 800 / 1700 / 7000 / 500；
  - 价格：BC 单抽 250 / 十连 2250（抽法 20）；组号 ≥ 30374（2022-08 起）的再带券付费（抽法 30005，186 号券）、每日特价（抽法 76）、保底券（170 / 171），
    和 30374 同一套；十连限定格由组里的 _limitedSectionCheck 行决定（services/gacha_draw）；
  - BOX 池（最高稀有度只有一个角色、没有 UP 的 46 种组，内容除头奖外都一样，55 份）：照原表留下来的 30464 不放回、抽完为止，只有付费换成 BC 250 / 2250
    （30464 收的 101 号道具只有月度登录奖励给，正好够它一箱；那些横幅上写的也是 BC）；
  - UP：组里最高稀有度中权重最大的几个角色放进 _gachaTarget（客户端显示 UP 头像），第一格 101 是标题占位（和现有卡池一致）；
  - 封面：现有的 45 张 ui_gacha_banner_* 都是某期的整张图（上面写着活动名和日期），补的池没有自己的图，用 ui_gacha_banner_00（「現在、イベントはありません」）这张中性的；
    有封面的组（wiki 的横幅，或者用角色卡面拼的，design/gacha_covers.py 给 covers 参数）用它自己的，图集和 sprite 行由那个脚本生成；
  - 排序：限定池在前，原有的常驻池（_order）整体移到后面，和原版一样；
  - 时间窗：结束时间写成 2023-01-01（早于 2030 年）：服务器按它判定这是限定池，只有排期配置里选中的才开。
用法：python design/gacha_history.py --bundles <design_bin_*.unity3d 所在目录> --out <输出目录> [--data <导出的 JSON 目录>]
  输出目录里得到打了补丁的 design_bin_1_*.unity3d（要装进客户端的设计包位置）和 gacha_box_JAPAN.json（服务器读，覆盖 data/design 里的同名文件）。
  重复运行结果一样：上一次补的行（时间窗是 START / END 那一对）先去掉再生成，对已经打过补丁的包重跑也一样。
  **客户端的设计包和服务器的 gacha_box_JAPAN.json 必须成对装**：包里有这些池而服务器的 JSON 里没有，服务器回「池不开」；反过来客户端不认。
  装设计包的位置：设备上 files/design/（文件名里的时间戳就是版本，已缓存旧包的设备要换掉同名文件）；对原版缓存重跑 export.py 会把 data/design/gacha_box_JAPAN.json
  覆盖回 27 行，之后要重新跑这个脚本。
"""
import argparse
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _sibling(name):
    """同目录的 export.py / pack.py。不按包导入：design 目录不是包，各脚本单独能跑。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gacha_history_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


export, pack = _sibling("export"), _sibling("pack")
DATA = os.path.join(os.path.dirname(HERE), "data", "design")
FIRST_ID, COVER = 30000, 1071003
COVER_SPRITE, COVER_SPAN = 1110000, 10000     # 自己有封面的组的 sprite id = COVER_SPRITE + (组号 - FIRST_ID)；这一段 id 现有的表里没人用（别的 id 有大到 2 亿的，不能只看下限）
PLAIN = {"_gachaMethod": 20, "_gachaMethod2": 0, "_dailyGachaMethod": 0, "_spTicket4": 0, "_spTicket5": 0, "_spTicket6": 0}
RECENT = {"_gachaMethod": 20, "_gachaMethod2": 30005, "_dailyGachaMethod": 76, "_spTicket4": 170, "_spTicket5": 171, "_spTicket6": 0}
RECENT_FROM = 30374
EXTRA_FROM = 31000                            # 这个组号起是 design/gacha_extra.py 补的组：价格用 PLAIN，排在别的限定池后面
ORDER_BASE = 100
PERMANENT = 10000                              # 常驻池的 _order 加上它：原版当期的限定池（11 – 41）排在常驻池（51 起）前面，补的池从 100 起编，常驻的要整体往后挪
START, END = "202001010000", "202301010000"
BC_BOX = {30464: 30964}                        # 组号: 卡池号。花嫁・エリィ 这一组 2021-08-25 开过收 BC 的 BOX 池（横幅还在），留下来的只有收月度券的那行，收 BC 的另补一行


def _catalog():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gacha_history_catalog", os.path.join(os.path.dirname(HERE), "server", "services", "gacha_catalog.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ups(rows):
    """UP 角色（最多 3 个放进 _gachaTarget）：和目录（services/gacha_catalog.ups_of，那边没有依赖，按路径加载）同一个选法，免得目录里的第一个 UP 和客户端显示的不一致。"""
    return _catalog().ups_of(rows)[:3]


def box_units(rows):
    """BOX 池（最高稀有度 ★5 只有一个角色、没有 UP）的 {稀有度: 份数}；不是 BOX 池返回 None。"""
    if ups(rows) or max(r["_gachaRarity"] for r in rows) != 5 or len(_catalog().top_weights(rows)) != 1:
        return None
    out = collections.Counter()
    for r in rows:
        out[r["_gachaRarity"]] += sum(n for rid, n in zip(r["_role"], r["_roleNumber"]) if rid)
    return dict(out) if out[5] else None                     # 头奖没有份数的箱子抽不到头奖，不当箱子


def box_columns(rows, units):
    """BOX 池的列，照原表留下来的 30464：_boxType 0（不放回）、_boxLimited = 一箱的份数、展示头奖；比例列按份数算，零头并给最低的稀有度。"""
    total = sum(units.values())
    share = {k: v * 10000 // total for k, v in units.items()}
    share[min(share)] += 10000 - sum(share.values())
    head = next(iter(_catalog().top_weights(rows)))
    return dict({COLUMNS[k]: v for k, v in share.items()}, _boxType=0, _boxLimited=total, _gachaTarget=[head, 0, 0, 0, 0], _gachaTargetInfo=[1, 0, 0, 0, 0])


def ratios(rows):
    """各稀有度的比例列（合计 10000）：常规 ★5 500 / ★4 1300 / ★3 8200（有 ★6 的用 30096 那套 ★6 500 / ★5 800 / ★4 1700 / ★3 7000），
    只给组里真有的稀有度，没有的那份并给组里最低的有份额的稀有度（客户端池详情照比例列显示，比例列写了组里没有的稀有度会显示成抽得到）。"""
    present = {r["_gachaRarity"] for r in rows}
    shares = {6: 500, 5: 800, 4: 1700, 3: 7000} if 6 in present else {5: 500, 4: 1300, 3: 8200}
    kept = {k: v for k, v in shares.items() if k in present}
    if not kept:
        return {}
    kept[min(kept)] += 10000 - sum(kept.values())
    return kept


COLUMNS = {1: "_n_ratio", 2: "_hn_ratio", 3: "_r_ratio", 4: "_sr_ratio", 5: "_ssr_ratio", 6: "_ur_ratio", 7: "_le_ratio"}


def drop_generated(rows):
    """上一次补的行（时间窗是 START / END 那一对）去掉，重新生成（改了常量重跑才生效；对已经打过补丁的包重跑也一样）。"""
    return [r for r in rows if not (r["_startTime"] == START and r["_endTime"] == END)]


def permanent_last(rows):
    """常驻的 BC 池（2030 年以后才结束，同 gacha_pools.is_limited）排到限定池后面，彼此的先后不变。_order 0 是新手的首次獎勵支援，留在最前面。"""
    return [{**r, "_order": r["_order"] + PERMANENT} if r["_gachaType"] == 2 and r["_endTime"] >= "2030" and 0 < r["_order"] < PERMANENT else r for r in rows]


def history_rows(gacha_rows, gacha_box_rows, template_row, covers=None):
    """补出来的行。gacha_box_rows 是现有的全部卡池行（合并后）；template_row 给没列出的字段（取现有的一行）；covers {组号: sprite id} 给有自己封面的组。"""
    used_groups = {b["_gachaGroupId"] for b in gacha_box_rows}
    used_ids = {b["_id"] for b in gacha_box_rows}
    by_group = collections.defaultdict(list)
    for r in gacha_rows:
        by_group[r["_gachaGroupId"]].append(r)
    out = []
    newest = max((g for g in by_group if g < EXTRA_FROM), default=FIRST_ID)
    for group in sorted(by_group):
        rows = by_group[group]
        if group < FIRST_ID or (group in used_groups or group in used_ids) and group not in BC_BOX or not any(rid for r in rows for rid in r["_role"]):
            continue
        row = dict(template_row)
        row.update(RECENT if RECENT_FROM <= group < EXTRA_FROM else PLAIN)
        row.update(_id=BC_BOX.get(group, group), _gachaGroupId=group, _order=ORDER_BASE + (newest - group if group < EXTRA_FROM else group - FIRST_ID), _gachaType=2, _boxType=1, resetCost=0, _boxLimited=0, _lastOne=0,
                   _fastGacha=0, _pregachaVersion=0, _mallId=0, _progressPrice=0, _dailyLimited=0, _unlockNotify=0, _dateTz=9, _startTime=START, _endTime=END,
                   _boxCover=(covers or {}).get(group, COVER), **{c: 0 for c in COLUMNS.values()})
        row.update({COLUMNS[k]: v for k, v in ratios(rows).items()})
        up = ups(rows)
        row.update(_gachaTarget=[101, *up, *([0] * 4)][:5], _gachaTargetPic=[0] * 5, _gachaTargetInfo=[0, *([1] * len(up)), *([0] * 4)][:5])
        units = box_units(rows)
        if units:
            row.update({c: 0 for c in COLUMNS.values()})
            row.update(PLAIN, **box_columns(rows, units))
        out.append(row)
    return out


def merge_sprites(existing, new):
    """sprite_JAPAN 的行：现有的原样留着，只去掉上一次补的封面行（id 在 COVER_SPRITE 起的这一段里），再加新的。"""
    return [r for r in existing if not COVER_SPRITE <= r["_id"] < COVER_SPRITE + COVER_SPAN] + new


def build(bundle_dir, out_dir, data_dir=DATA, covers=None):
    """covers：{"boxes": {组号: sprite id}, "sprites": [sprite_JAPAN 的新行]}（design/gacha_covers.py 生成）；不给就都用占位封面。"""
    os.makedirs(out_dir, exist_ok=True)
    covers = covers or {"boxes": {}, "sprites": []}
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    import UnityPy
    original, src = {}, None
    for path in sorted(glob.glob(os.path.join(bundle_dir, "design_bin_*.unity3d"))):
        for o in UnityPy.load(path).objects:
            if o.type.name == "TextAsset":
                a = o.read()
                if a.m_Name in ("gacha_box", "gacha_box_JAPAN", "sprite_JAPAN"):
                    raw = a.m_Script.encode("utf-8", "surrogateescape") if isinstance(a.m_Script, str) else bytes(a.m_Script)
                    original[a.m_Name] = export.read_table(raw, schema[a.m_Name])
                    src = path if a.m_Name == "gacha_box_JAPAN" else src
    if src is None or set(original) != {"gacha_box", "gacha_box_JAPAN", "sprite_JAPAN"}:
        raise FileNotFoundError("%s 里没有带 gacha_box / gacha_box_JAPAN / sprite_JAPAN 的 design_bin_*.unity3d" % bundle_dir)
    original["gacha_box_JAPAN"] = drop_generated(original["gacha_box_JAPAN"])
    sprites = merge_sprites(original["sprite_JAPAN"], covers["sprites"])
    base = {r["_id"]: r for r in original["gacha_box"]}
    base.update({r["_id"]: r for r in original["gacha_box_JAPAN"]})
    with open(os.path.join(data_dir, "gacha.json"), encoding="utf-8") as f:
        gacha_rows = json.load(f)
    with open(os.path.join(data_dir, "gacha_JAPAN.json"), encoding="utf-8") as f:
        gacha_japan = json.load(f)
    gacha_rows = list({r["_id"]: r for r in gacha_rows + gacha_japan}.values())
    added = history_rows(gacha_rows, list(base.values()), base[30471], covers["boxes"])
    japan = permanent_last(original["gacha_box_JAPAN"] + added)
    pack.patch_bundle(src, os.path.join(out_dir, os.path.basename(src)), {"gacha_box_JAPAN": japan, "sprite_JAPAN": sprites, "gacha_JAPAN": gacha_japan})
    with open(os.path.join(out_dir, "gacha_box_JAPAN.json"), "w", encoding="utf-8") as f:
        json.dump(japan, f, ensure_ascii=False, separators=(",", ":"))
    return added


def listing(added):
    """每个补出来的池：号、UP 角色（可能没有）、各稀有度的角色数，给选「当前开放哪个」用（以后的管理界面从这里取）。"""
    return ["%d  UP %s" % (r["_id"], [x for x in r["_gachaTarget"][1:] if x] or "-") for r in added]


def main():
    ap = argparse.ArgumentParser(description="历史卡池补回")
    ap.add_argument("--list", action="store_true", help="列出补出来的池和它们的 UP 角色")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--data", default=DATA)
    a = ap.parse_args()
    added = build(a.bundles, a.out, a.data)
    print("补出 %d 个卡池行 → %s" % (len(added), a.out))
    if a.list:
        print(os.linesep.join(listing(added)))


if __name__ == "__main__":
    main()
