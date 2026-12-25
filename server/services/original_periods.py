"""原版的开放顺序：把历史卡池和活动按原版的日期排成一期一期，给管理页的普通设置用。纯函数。

时间轴是 wiki 逐期横幅（data/gacha_banners.json：栏目、起止日、UP 角色名）：有新卡池开始的日子是一期的开始，到下一期开始为止（大约一周）。
一期里有：
  卡池  那时还开着的横幅（开始 ≤ 期初 < 结束），换成我们的卡池组（groups_of）；
  活动  训练活动和活动副本里原版档期和这一期有重叠的。
没有横幅数据时按活动的开始日分期。卡池和活动都没有的期不列。
结束日写错的横幅（不晚于开始日）只算它开始的那一期。
"""
from datetime import date, timedelta

from . import gacha_catalog as CATALOG

BOX = "BOX"                                    # 栏目名带 BOX 的横幅写的是头奖

BOX_MARK = "（BOX）"                            # 缺的是 BOX 池时加在角色名后面：同一个角色的 UP 池可能是开着的


class Matcher:
    """横幅 → 卡池组。items 是 gacha_catalog.build 的条目（没合并的）。"""

    def __init__(self, items):
        self.items = items
        self._names, self._known = {n for it in items for n in (*it["up_names"], *it["pool_names"])}, {}

    def _written(self, name):
        """横幅上的一个名字可以指哪些角色名（同一个名字要查几百次，记下来）。"""
        if name not in self._known:
            self._known[name] = {n for n in self._names if CATALOG.same_name(n, name)}
        return self._known[name]

    def _pick(self, found, banner):
        """同一个 UP 有几个组：配了这张横幅的优先，再看日期最近的，没有日期的取组号最大的（合并时留的也是它）。"""
        def key(it):
            gap = abs((date.fromisoformat(it["date"]) - date.fromisoformat(banner["start"])).days) if it["date"] else None
            return (it["cover"] != banner["file"], gap is None, gap or 0, -it["id"])
        return min(found, key=key) if found else None

    def _within(self, names, field):
        """field 里的角色全在 names 里的组；按 pool_names 找时只要没有 UP、最高稀有度只有一个角色的。"""
        meant = set().union(*map(self._written, names))
        return [it for it in self.items if it[field] and meant.issuperset(it[field]) and (field == "up_names" or not it["up_names"] and len(it[field]) == 1)]

    def groups_of(self, banner):
        """→ ([组], [没有对应卡池的角色名])。先用 UP 最多的组去盖横幅上的名字（整张横幅一个组的就是它），剩下的名字再找更小的组，直到单 UP 的；
        还剩的找最高稀有度只有这个角色、没有 UP 的组。BOX 横幅只找后一种：同一个角色的 UP 池不是它。"""
        box = BOX in banner["column"]
        found, left = [], list(banner["names"])
        for field in ("pool_names",) if box else ("up_names", "pool_names"):
            while left:
                fits = self._within(left, field)
                size = max((len(it[field]) for it in fits), default=0)
                it = self._pick([it for it in fits if len(it[field]) == size], banner)
                if it is None:
                    break
                found.append(it)
                left = [w for w in left if not any(CATALOG.same_name(n, w) for n in it[field])]
        return found, [name + BOX_MARK if box else name for name in left]


def build(items, banners, activities):
    """→ [{"start", "end", "pools": [组], "missing": [角色名], "activities": [活动]}]，按日期从早到晚；end 是下一期的开始日（最后一期是最晚的结束日）。
    activities：[{"start", "end", …}]，ISO 日期，没有日期的不排进来；条目原样放回。"""
    activities = [a for a in activities if a["start"] and a["end"]]
    starts = sorted({b["start"] for b in banners} or {a["start"] for a in activities})
    if not starts:
        return []
    last = max([e["end"] for e in banners or activities if e["end"]] + [(date.fromisoformat(starts[-1]) + timedelta(7)).isoformat()])
    matcher = Matcher(items)
    matched = [(b, *matcher.groups_of(b)) for b in banners]
    out = []
    for start, end in zip(starts, [*starts[1:], last]):
        pools, missing = {}, []
        for b, found, lost in matched:
            if b["start"] == start or b["start"] < start < (b["end"] or ""):
                pools.update({it["id"]: it for it in found})
                missing += [n for n in lost if n not in missing]
        shown = [a for a in activities if a["start"] < end and a["end"] > start]
        if pools or shown:
            out.append({"start": start, "end": end, "pools": list(pools.values()), "missing": missing, "activities": shown})
    return out


def open_day(start, period, today):
    """一期里的活动现在从哪天算开放：原版在期初之前就开始的，提前同样的天数（逐日放的关已经放出来的照样开着）；期中才开始的当天就开。"""
    already = (date.fromisoformat(period) - date.fromisoformat(start)).days
    return (today - timedelta(max(0, already))).isoformat()
