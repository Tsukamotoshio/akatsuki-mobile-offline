"""卡池目录：把 gacha 表里的活动组（历史卡池）整理成可筛选、可核对的清单，给「选哪些池开放」用（以后管理界面的下拉菜单从这里取）。纯函数，只读设计表。

每个条目（组）：
  id / group  卡池号（= 组号）；up / up_names  UP 角色（最高稀有度里权重最大的，整池等权重的算没有 UP）及名字；
  element / klass  第一个 UP 角色的属性（ElementType 1 地 2 水 3 火 4 风 5 时 6 空 7 幻）和职业（ClassType 1 – 6）；
  kind  single_up 单 UP / multi_up 多 UP / no_up 整池等权重（属性别、BOX 之类）/ six 带 ★6；
  status  对照 wiki「期間限定ガチャ一覧」的核对结果（见 verify）；date / column  对上的那一期的日期和栏目（对不上是空）；
  merged  按 UP 组合合并掉的其他卡池号（合并规则：UP 组合相同的只留组号最大的，没有 UP 的按最高稀有度角色名单合并）。
核对（verify）：wiki 总表每周一行、每个栏目（购入コイン / イベント支援 / 月末支援 / 特設 / FES / 90BOX …）列着当期的 UP 角色名，
  角色名和游戏里的名字写法不完全一样（wiki 写「フィー」，游戏里是「フィー・クラウゼル」；带《》称号的写法不同；复刻标记 (再)），按下面的规则对（same_name）：
  去掉（再），称号留着或去掉两种写法，写法相同或一个是另一个加「・」的前缀。不按子串对：wiki 的「アリサ」不是「まじかる・アリサ」。
  full 全部 UP 角色名都在同一期里；partial 一半以上；weak 只有一部分；none 整个总表里没有这些角色当过 UP（这类最可能是没上线过的）；
  UP 名字 ≥ 5 个的（FES 之类整池里一大批角色同权重）wiki 不会逐个列，核对没有意义，一律 wide（不下结论）；
  unverifiable 整池等权重：wiki 只列 UP（BOX 栏只列头奖），查不到整池的内容，池越大越容易恰好对上某一期，不下结论。
  event 对上的期只有 wiki 的「イベント」栏（活动奖励角色，不是常规卡池 UP；お祭り・ギルバート这类），是活动配的池，算有记录但不是卡池期。
  同一个 UP 组合有几个组、wiki 里有几期：组按组号、期按日期依次对应（给 date / column）；组多于期的，多出来的标 extra。
封面（cover）：wiki 同一页的逐期小表给了每期的卡池横幅（文件名、起始日、UP 角色，design/gacha_wiki.py 的 gacha_banners.json）。
  有日期的组按「起始日差 ≤ 7 天、UP 名字对上至少一半」找横幅，一张横幅只给一个组；剩下的组角色和某张横幅一个不差就共用那张；
  还没有的用角色卡面拼一张（design/gacha_covers.py 画，文件名 group_<组号>.jpg，cast 是画上去的角色）。
局限：wiki 总表是游戏更新的逐周记录，不是卡池的设计数据；总表里有 2023-06 之后（我们的设计数据截止后）的期，我们没有组；
  近期上线的几个角色（如 Xmas・トワ）连 role 表里都没有，对应的池无从恢复。
"""
import datetime
import functools
import re
from collections import defaultdict

FIRST_GROUP = 30000
STATUS_ORDER = ("full", "partial", "weak", "event", "none", "wide", "unverifiable")
WIDE = 5
EVENT_COLUMN = "イベント"


def role_name(design, rid, table="text"):
    row = design.row("role", rid)
    info = design.row("role_model_info", row["_modelInfo"]) if row else None
    text = design.row(table, info["_name"]) if info else None
    return text["_text"] if text else None


@functools.lru_cache(maxsize=None)
def _keys(name):
    """名字的两种写法：称号留着（《緋》のローゼリア → 緋ローゼリア）和称号去掉（→ ローゼリア）。称号整个是名字的（《銀》）只有前一种。"""
    base = re.sub(r"[（(]LE[）)]", "", name).replace(" ", "").replace("　", "").replace("緋の", "緋")
    kept = re.sub(r"《([^》]*)》の?", lambda m: m.group(1), base)
    dropped = re.sub(r"《[^》]*》の?", "", base)
    return {k for k in (kept, dropped) if k}


@functools.lru_cache(maxsize=None)                   # 名字一共几百个，核对和配横幅时同一对要比几十次
def same_name(game, wiki):
    """游戏里的角色名和 wiki 的写法是不是同一个角色：写法相同，或一个是另一个加「・」的前缀（wiki 写「フィー」指本体「フィー・クラウゼル」）。
    不能按子串对：wiki 的「アリサ」指本体，不是「まじかる・アリサ」「晴着・アリサ」这些衣装变体（子串规则让一期对上十来个衣装，审查实测抓到）。"""
    for a in _keys(game):
        for b in _keys(re.sub(r"[（(]再[）)]", "", wiki)):
            if a == b or a.startswith(b + "・") or b.startswith(a + "・"):
                return True
    return False


def top_weights(rows):
    """最高稀有度里 {角色: 权重}（同一个角色在几格里取最大）。"""
    top = max((r["_gachaRarity"] for r in rows), default=0)
    out = {}
    for r in rows:
        if r["_gachaRarity"] == top:
            for rid, w in zip(r["_role"], r["_roleRatio"]):
                if rid and w > 0:
                    out[rid] = max(out.get(rid, 0), w)
    return out


def ups_of(rows):
    """UP 角色：权重最大的几个；整池等权重（或只有一个角色）没有 UP。"""
    weights = top_weights(rows)
    if not weights or len(set(weights.values())) == 1:
        return []
    best = max(weights.values())
    return sorted(rid for rid, w in weights.items() if w == best)


def _overlap(names, entry):
    return sum(1 for n in names if any(same_name(n, w) for w in entry["names"]))


def _is_box(entry):
    """BOX 池的期或横幅：只配给没有 UP 的组，UP 池不用它（同一个角色两种池都开过）。"""
    return "BOX" in entry.get("column", "")


def verify(names, uniform, entries):
    """→ (status, 对上的期的下标列表)。entries 是 wiki 的期：{"date", "column", "names": [...]}。"""
    if uniform:                                       # 整池等权重：wiki 只列 UP 或 BOX 头奖，池越大越容易「恰好」对上某一期，没有区分度，不下结论
        return "unverifiable", []
    if not names:
        return "none", []
    if len(names) >= WIDE:
        return "wide", []
    scored = [(_overlap(names, e) / len(names), j) for j, e in enumerate(entries) if not _is_box(e)]           # BOX 栏的期是另一种池
    best = max((s for s, _ in scored), default=0)
    status = "full" if best >= 1 else "partial" if best >= 0.5 else "weak" if best > 0 else "none"
    hits = [j for s, j in scored if s >= best and best > 0]
    if hits and all(entries[j]["column"] == EVENT_COLUMN for j in hits):       # 只在「イベント」栏出现过：活动奖励角色（这个活动配的支援池），不是常规的卡池 UP
        status = "event"
    return status, hits


def build(design, wiki_rows=(), banners=()):
    """全部历史组的条目（还没合并）。wiki_rows、banners 是 design/gacha_wiki.py 的输出。"""
    entries = sorted(({"date": r["date"], "column": c, "names": [re.sub(r"[（(]再[）)]", "", n).strip() for n in names]}
                      for r in wiki_rows for c, names in r["pools"].items() if names), key=lambda e: (e["date"], e["column"]))
    groups = defaultdict(list)
    for row in design.table("gacha").values():
        if row["_gachaGroupId"] >= FIRST_GROUP:
            groups[row["_gachaGroupId"]].append(row)
    out = []
    for group in sorted(groups):
        rows = groups[group]
        if not any(rid for r in rows for rid in r["_role"]):
            continue
        weights, ups = top_weights(rows), ups_of(rows)
        names = [n for n in (role_name(design, r) for r in ups) if n]
        pool_names = [n for n in (role_name(design, r) for r in weights) if n]
        first = design.row("role", ups[0]) if ups else None
        status, hits = verify(names, not ups, entries) if entries else ("unverifiable", [])
        out.append({"id": group, "group": group, "up": ups, "up_names": names, "pool_names": pool_names, "element": first["_element"] if first else 0,
                    "klass": first["_class"] if first else 0, "size": len({rid for r in rows for rid in r["_role"] if rid}),
                    "kind": "six" if any(r["_gachaRarity"] == 6 for r in rows) else "no_up" if not ups else "single_up" if len(ups) == 1 else "multi_up",
                    "status": status, "hits": hits, "date": None, "column": None, "extra": False, "cover": None, "cast": (ups or list(weights))[:CAST], "merged": []})
    _assign_dates(out, entries)
    assign_covers(out, banners)
    for it in out:
        it["cover"] = it["cover"] or PAINTED % it["id"]
    return out


COVER_DAYS = 7
CAST = 5                                          # 拼的封面上最多画几个角色
PAINTED = "group_%d.jpg"


def _day(text):
    return datetime.date.fromisoformat(text).toordinal()


def assign_covers(items, banners):
    """给有日期的组配横幅：起始日差 ≤ COVER_DAYS 天、UP 名字对上至少一半；先配差得最小、对得最全的，一张横幅只给一个组（it["cover"] = 横幅的文件名）；
    剩下的再由 _reuse_covers 按角色配。"""
    pairs, days = [], [_day(b["start"]) for b in banners]
    for it in items:
        if not it["up_names"] or not it["date"]:
            continue
        day = _day(it["date"])
        for j, b in enumerate(banners):
            gap = abs(days[j] - day)
            if gap > COVER_DAYS or _is_box(b):
                continue
            hit = sum(1 for n in it["up_names"] if any(same_name(n, w) for w in b["names"])) / max(len(it["up_names"]), len(b["names"]), 1)
            if hit >= 0.5:
                pairs.append((gap, -hit, it["id"], j))
    used, done = set(), set()
    by_id = {it["id"]: it for it in items}
    for gap, _, gid, j in sorted(pairs):
        if gid not in done and j not in used:
            by_id[gid]["cover"] = banners[j]["file"]
            done.add(gid)
            used.add(j)
    _reuse_covers(items, banners, used)


def _reuse_covers(items, banners, used):
    """按日期没配上的组：角色和横幅写的一个不差就用那张（没有 UP、最高稀有度只有一个角色的组，看那个角色），复刻的几期可以共用一张。
    先用还没配给别的组的，再挑日期最近的；组没有日期的按组号前后有日期的组估（组号大致按时间排）。"""
    dated = sorted((it["id"], _day(it["date"])) for it in items if it["date"])

    def when(it):
        near = sorted(dated, key=lambda d: abs(d[0] - it["id"]))[:5]
        return _day(it["date"]) if it["date"] else sorted(d for _, d in near)[len(near) // 2] if near else 0

    for it in items:
        names = it["up_names"] or (it["pool_names"] if len(it["pool_names"]) == 1 else [])
        if it["cover"] or not names:
            continue
        same = [j for j, b in enumerate(banners) if _is_box(b) == (not it["up_names"]) and len(b["names"]) == len(names) and all(any(same_name(n, w) for w in b["names"]) for n in names)]
        if same:
            best = min(same, key=lambda j: (j in used, abs(_day(banners[j]["start"]) - when(it)), j))
            it["cover"] = banners[best]["file"]
            used.add(best)


def _assign_dates(items, entries):
    """同一个 UP 组合的几个组按组号、对上的期按日期依次对应；组多于期的，多出来的标 extra。"""
    by_up = defaultdict(list)
    for it in items:
        if it["hits"] and it["up"] and it["status"] in ("full", "partial"):
            by_up[tuple(it["up"])].append(it)
    for members in by_up.values():
        dates = sorted({j for it in members for j in it["hits"]})
        for it, j in zip(sorted(members, key=lambda x: x["id"]), dates):
            it["date"], it["column"] = entries[j]["date"], entries[j]["column"]
        for it in sorted(members, key=lambda x: x["id"])[len(dates):]:
            it["extra"] = True
    for it in items:
        if it["hits"] and it["status"] in ("full", "partial", "event") and not it["date"] and not it["extra"]:
            e = entries[it["hits"][0]]
            it["date"], it["column"] = e["date"], e["column"]


def dedupe(items):
    """UP 组合相同的合并，留组号最大的；没有 UP 的按最高稀有度角色名单合并。返回新列表（条目是拷贝，merged 记被合并掉的）。"""
    groups = defaultdict(list)
    for it in items:
        groups[("up", tuple(it["up"])) if it["up"] else ("pool", tuple(sorted(it["pool_names"])))].append(it)
    out = []
    for members in groups.values():
        members = sorted(members, key=lambda x: x["id"])
        keep = dict(members[-1])
        keep["merged"] = [m["id"] for m in members[:-1]]
        out.append(keep)
    return sorted(out, key=lambda x: -x["id"])


def filter_items(items, name=None, element=None, klass=None, kind=None, id_min=None, id_max=None, status=None, hide_extra=False):
    """筛选：name 是 UP 角色名里的子串（也查整池名单里没有 UP 的池）；其余是相等；status 可以给多个（逗号分隔或列表）。"""
    wanted = set(status.split(",") if isinstance(status, str) else status or ())
    out = []
    for it in items:
        if name and not any(name in n for n in (it["up_names"] or it["pool_names"])):
            continue
        if element and it["element"] != element or klass and it["klass"] != klass or kind and it["kind"] != kind:
            continue
        if id_min and it["id"] < id_min or id_max and it["id"] > id_max or wanted and it["status"] not in wanted or hide_extra and it["extra"]:
            continue
        out.append(it)
    return out

