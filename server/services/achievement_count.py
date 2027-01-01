"""成就的计数和达成。规则（什么事加什么计数、哪个计数对哪些成就）在 rules/achievement_counts.json。

各处只记数：count(s, now, {事件: 次数})，模块里是 ctx.emit("count", what={...})。结算只在 settle 做一处：客户端每 5 秒轮询一次成就（Poll），
轮询、成就同步、打开フェスティバル面板时调。结算 = 换日清零 → 把各处发出去的角色、米拉、饰品折成次数 → 算进度、达成 → 变了的进度排队给客户端。

存档键（沿用旧实现）：achievements {成就: 达成时间}、achv_rewarded [已领]、achv_pending [{t, id, v1, v2}]（等轮询取走）、achv_pct_snapshot {成就: 上次告诉客户端的百分比}；
  计数：achv_daily {"day", "counts"}、achv_weekly {"week", "counts"}、achv_monthly {"month", "counts"}、achv_cum、TOP 里的三个、raid_all {"total", "battles", "best"}；
  achv_seen（新加）：上次结算时角色、米拉、饰品的累计获得数（services/bag.GAINED、currency 的 GAINED）。
每日、每周、每月的成就在换期时撤掉（达成、已领、通知），给客户端排 Expired，下一期可以再拿。
"""
import json
import os
from functools import lru_cache

from . import beginner_carnival as BC
from . import notification as NT
from . import quest as QS
from . import strength as ST
from . import training_event as TE
from .achievement import expirations, notification_of, reward_of, total_point, unclaimed
from .airship import COOKING_RECIPES
from .airship import KEY as SHIP
from .bag import GAINED, ROLE_PREFIX
from .currency import GAINED as MONEY_GAINED
from .role_data import instances
from ..core.clock import business_day
from ..ids import C_NOTIFICATION

RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "achievement_counts.json")
SEEN = "achv_seen"
PERIODS = {"d_": ("achv_daily", "day", "%Y%m%d"), "w_": ("achv_weekly", "week", "%G-W%V"), "m_": ("achv_monthly", "month", "%Y-%m")}
TOP = ("train_count", "char_train_count", "qb_clear_count")                       # 直接放在存档顶层的计数
BOOKS = ("achv_daily", "achv_weekly", "achv_monthly", "achv_cum", *TOP, "raid_all")
KEYS = ("achievements", "achv_rewarded", "achv_pending", "achv_pct_snapshot", SEEN, NT.KEY, *BOOKS)
ACHIEVED, POINT, PERCENT, EXPIRED, EXPIRATION = 1, 2, 3, 4, 5                                      # Result 的类型
EXPLORE, RECOLLECTION, MATERIAL = 1, 50, 99                                       # training_event：探索的 _book；回想バトル、素材探索地的 _chapter
MATERIAL_CLASS = 3                                                                # item._class：素材
EVENT_ITEM, CHALLENGE, BONUS_UP = 200091000, 971, (981, 991, 100000000)
ROLE_LEVEL = 30


@lru_cache(None)
def rules():
    with open(RULES, encoding="utf-8") as f:
        raw = json.load(f)
    spread = lambda ids: [i for x in ids for i in (range(x[0], x[1] + 1) if isinstance(x, list) else (x,))]
    out = {**raw, "counts": {i: key for key, ids in raw["counts"].items() for i in spread(ids)},
           "facts": {i: key for key, ids in raw["facts"].items() for i in spread(ids)},
           **{name: {int(i): v for i, v in raw[name].items()} for name in ("quests", "groups", "need", "regions", "layers")}}
    out["levels"] = {first + n: level + n for first, level, count in raw["levels"] for n in range(count)}
    out["reset"] = {mark: {i for i, key in out["counts"].items() if key.startswith(mark)} for mark in PERIODS}
    out["reset"]["d_"] |= set(out["groups"])
    return out


# ---- 记数 ----
def _roll(s, now):
    """换了日、周、月：清掉那一期的计数，撤掉那一期的成就，告诉在线的客户端下一次重置的时刻（不然剩余时间变成负数）。"""
    day, done = business_day(now), s.get("achievements") or {}
    for (mark, (book, field, form)), end in zip(PERIODS.items(), expirations(now)):
        if (s.get(book) or {}).get(field) == day.strftime(form):
            continue
        if s.get(book):
            s.setdefault("achv_pending", []).append({"t": EXPIRATION, "id": end["type"], "v1": end["time"], "v2": end["is_cyclic"]})
        s[book] = {field: day.strftime(form), "counts": {}}
        over = {i for i in rules()["reset"][mark] if str(i) in done}
        for i in sorted(over):
            del done[str(i)]
            s.setdefault("achv_pending", []).append({"t": EXPIRED, "id": i, "v1": 0})
        if over:
            s["achv_rewarded"] = [i for i in s.get("achv_rewarded") or [] if int(i) not in over]


def _book(s, key):
    if key in TOP:
        return s
    return s[PERIODS[key[:2]][0]]["counts"] if key[:2] in PERIODS else s.setdefault("achv_cum", {})


def count(s, now, what):
    """what：{事件: 次数}，事件见规则文件的 events。"""
    _roll(s, now)
    for event, n in what.items():
        for key in rules()["events"][event] if n else ():
            book = _book(s, key)
            book[key] = int(book.get(key) or 0) + int(n)


def best(s, values):
    """{永久计数: 值}：只记历来最高的（公会的等级和技术）。"""
    book = s.setdefault("achv_cum", {})
    for key, n in values.items():
        book[key] = max(int(book.get(key) or 0), n)


def raid(s, now, hurt):
    total = s.setdefault("raid_all", {})
    total.update(total=int(total.get("total") or 0) + hurt, battles=int(total.get("battles") or 0) + 1, best=max(int(total.get("best") or 0), hurt))
    count(s, now, {"raid": 1, "raid_damage": hurt, "raid_zero": int(not hurt)})


def _absorb(design, s, now):
    """角色、みっしぃ、饰品、米拉从很多地方来，发放的函数只累加总数，这里把上次以来多出来的折成次数。第一次只记下总数。"""
    gained = s.get(GAINED) or {}
    roles = {int(k[len(ROLE_PREFIX):]): n for k, n in gained.items() if k.startswith(ROLE_PREFIX)}
    totals = {"role": sum(roles.values()), "mishi": sum(n for rid, n in roles.items() if rid in mishi(design)), "accessory": gained.get("accessory", 0),
              "mira": int((s.get("currencies") or {}).get(MONEY_GAINED) or 0)}
    seen = s.get(SEEN)
    if seen != totals:
        if seen is not None:
            count(s, now, {key: max(0, n - seen.get(key, 0)) for key, n in totals.items()})
        s[SEEN] = totals


# ---- 从表里算的 ----
@lru_cache(4)
def mishi(design):
    """みっしぃ系的角色 id（模型名里有「みっしぃ」）。"""
    text = lambda i: (design.row("text_jp", i) or {}).get("_text") or ""
    return frozenset(i for i, r in design.table("role").items() if "みっしぃ" in text((design.row("role_model_info", r["_modelInfo"]) or {}).get("_name")))


@lru_cache(4)
def dishes(design):
    """飞行船调理室做得出的料理。"""
    return frozenset(i for r in design.table("cabin_recipe").values() if r["_recipe_type"] in COOKING_RECIPES for i in r["_recipe_id"] if i)


@lru_cache(4)
def _stages(design):
    """(章节评价组 → 这一组的星, (探索地的章, 难度) → 关, (章, 难度, 层) → 关, 全部探索地的关)。"""
    stars, areas, layers, explored = {}, {}, {}, set()
    for i, r in design.table("training_event").items():
        if r["_chapterAchvGroup"]:
            stars.setdefault(r["_chapterAchvGroup"], set()).update(str(a) for a in r["_stageAchv"] if a)
        if r["_book"] == EXPLORE and r["_chapter"] != RECOLLECTION:
            explored.add(str(i))
            if r["_chapter"] != MATERIAL:
                areas.setdefault((r["_chapter"], r["_difficulty"]), set()).add(str(i))
                layers.setdefault((r["_chapter"], r["_difficulty"], r["_section"] + 1), set()).add(str(i))
    return stars, areas, layers, explored


def _late(design, rid):
    """★5 的这个形态是不是从 ★1 一路觉醒来的。"""
    came = {r["_next"]: i for i, r in design.table("role").items() if r["_next"] and r["_next"] != i}
    seen, at = set(), rid
    while at in came and at not in seen:
        seen.add(at)
        at = came[at]
    return design.row("role", rid)["_rarity"] == 5 and design.row("role", at)["_rarity"] == 1


# ---- 各种事对应的次数 ----
def drawn(design, rids):
    stars = [(design.row("role", int(rid)) or {}).get("_rarity") for rid in rids]
    return {"gacha": len(stars), "gacha_star2": stars.count(2), "gacha_star4": stars.count(4)}


def awakened(design, result):
    """result：role_advancing.advance 的结果。"""
    if not result["ok"]:
        return {"awaken_fail": 1}
    star = design.row("role", result["old_id"])["_rarity"]
    out = {"awaken": 1, "awaken_special": int(result["special"])}
    if 2 <= star <= 5:
        out["awaken_star%d" % star] = 1
    if result["id"] != result["old_id"]:
        out["awaken_star1_to_5"] = int(_late(design, result["id"]))
    return out


def materials(design, items):
    """items（{物品: 件数}）里「素材」的件数。"""
    return sum(n for i, n in items.items() if (design.row("item", int(i)) or {}).get("_class") == MATERIAL_CLASS)


def stage_materials(design, row, items):
    """在 training_event 的这一关拿到的素材件数：只有探索地的算。"""
    return materials(design, items) if row["_book"] == EXPLORE and row["_chapter"] != RECOLLECTION else 0


def stage_cleared(design, row, items, times=1):
    """通关一个 training_event 的关：items 是这几次一共拿到的 {物品: 件数}。"""
    out = {**{key: times for key in BC.stage_cleared(row)}, "material": stage_materials(design, row, items)}
    if row["_book"] == EXPLORE and row["_chapter"] != RECOLLECTION:
        out["event_explore" if row["_chapter"] == MATERIAL else "explore"] = times
    elif row["_type"] == 1:
        out["training_battle"] = times
        if row["_book"] == EXPLORE:
            out["recollection"] = times
    return out


# ---- 进度 ----
def cumulative_needs(design):
    """期限付き実績里按累计数达成的 {成就: (存档键, 里面的计数键, 门槛)}：
    「イベントアイテムGET」（200091000）：累计获得的火のエレメント；「実績チャレンジ」（971）：毎日実績通算 N 回；它的 Bonus UP 小 / 中 / 大三组条件是
    「バッジ購入＆毎日実績通算 N 回」，_checkCount 都填 1，N 和 971 的同一档相同。バッジ原版要付费买，这里付费内容免费，不要バッジ。"""
    groups = {}
    for i, r in sorted(design.table("achievement").items()):
        groups.setdefault(r.get("_achvParent"), []).append((i, r.get("_checkCount")))
    steps = groups.get(CHALLENGE, [])
    out = {i: (GAINED, "8351", need) for i, need in groups.get(EVENT_ITEM, [])}
    out.update({i: ("achv_cum", "cum_daily_done", need) for i, need in steps})
    for group in BONUS_UP:
        out.update({i: ("achv_cum", "cum_daily_done", need) for (i, _), (_, need) in zip(groups.get(group, []), steps)})
    return out


_needs = lru_cache(4)(cumulative_needs)


def _facts(design, s, power):
    rarity = [(design.row("role", rid) or {}).get("_rarity") for _, _, rid in instances(s)]
    ship, raids, levels = s.get(SHIP) or {}, s.get("raid_all") or {}, s.get("role_lv") or {}
    cabins = [cab for place in ("cabins", "storage") for cab in (ship.get(place) or {}).values()]
    cleared = _stages(design)[3] & set(s.get(TE.CLEARED) or {})
    return {**{"star%d" % n: rarity.count(n) for n in range(3, 7)}, "members": len(rarity), "explored": len(cleared) + len(s.get("dgn_cleared") or ()),
            "ship_rank": int(ship.get("rank") or 0), "ship_level": int(ship.get("rank") or 0) + 1,
            "cabins": max(len(cabins), int((s.get("achv_cum") or {}).get("cum_cabin_build") or 0)),
            "facilities": len({tech for cab in cabins for tech in cab.get("tech") or ()}),
            "raid_best": int(raids.get("best") or 0), "raid_battles": int(raids.get("battles") or 0), "raid_total": int(raids.get("total") or 0),
            "team": len(s.get("deploy") or ()), "level30": int(any(int((levels.get(uid) or {}).get("lv") or 1) >= ROLE_LEVEL for _, uid, _ in instances(s))),
            "power": power}


def _wants_power(design, s):
    done, ids = s.get("achievements") or {}, [i for i, key in rules()["facts"].items() if key == "power"] + BC.power_tasks(design)
    return any(str(i) not in done for i in ids)


def progress(design, s, power=int):
    """{成就: (当前, 门槛)}，只有手游表里有的。power()：现在的队伍总战力，都达成了就不算。"""
    rule, rows, done = rules(), design.table("achievement"), s.get("achievements") or {}
    strength = power() if _wants_power(design, s) else 0
    need = lambda i: rule["need"].get(i) or rows[i]["_checkCount"]
    facts, level, out = _facts(design, s, strength), int(s.get("player_lv") or 1), {}
    books = {mark: (s.get(book) or {}).get("counts") or {} for mark, (book, *_) in PERIODS.items()}
    for i, key in rule["counts"].items():
        book = s if key in TOP else books.get(key[:2], s.get("achv_cum") or {})
        out[i] = (int(book.get(key) or 0), i)
    out.update({i: (facts[key], i) for i, key in rule["facts"].items()})
    out = {i: (now, need(i)) for i, (now, _) in out.items() if i in rows}
    for i, groups in rule["groups"].items():
        if i in rows:
            out[i] = (sum(1 for a, (now, n) in out.items() if a not in rule["groups"] and rows[a]["_achvParent"] in groups and now >= n), need(i))
    out.update({i: (int(level >= at), 1) for i, at in rule["levels"].items() if i in rows})
    out.update({i: (int((QS.get(s, qid) or {}).get("status") == QS.COMPLETED), 1) for i, qid in rule["quests"].items() if i in rows})
    stars, areas, layers, _ = _stages(design)
    cleared = s.get(TE.CLEARED) or {}
    for group, ids in stars.items():                                                 # 章节训练评价：这一组拿到几颗星
        got = sum(1 for a in ids if a in done)
        out.update({i: (got, rows[i]["_checkCount"]) for i in range(group * 100 + 1, group * 100 + 4) if i in rows})
    want = {first + hard: areas.get((chapter, hard)) for first, chapter in rule["regions"].items() for hard in range(3)}
    want.update({i: layers.get((chapter, hard, floor)) for i, (chapter, hard, floor) in rule["layers"].items()})
    out.update({i: (sum(1 for x in ids if x in cleared), len(ids)) for i, ids in want.items() if ids and i in rows})
    out.update({i: (int((s.get(book) or {}).get(key) or 0), n) for i, (book, key, n) in _needs(design).items()})
    out.update(BC.progress(design, s, strength))
    return out


# ---- 达成 ----
def _waiting(design, s, nid):
    """共用通知 nid 的成就里还有达成了没领的（実績チャレンジ和它的 Bonus UP 四条共用一个）。"""
    return any(notification_of(design, i) == nid for i in unclaimed(design, s))


def _tidy(design, s, ids):
    """这些成就领了或者撤了：没有别的在等，就摘掉通知。返回通知的变更。"""
    notes, changes = s.setdefault(NT.KEY, {}), []
    for nid in {notification_of(design, i) for i in ids} - {0}:
        if str(nid) in notes and not _waiting(design, s, nid):
            changes += NT.remove(notes, nid)
    return changes


def grant(design, s, now, ids, silent=False):
    """达成这些成就（已经有的跳过）。silent：不弹横幅。返回 (新达成的, 通知的变更)。"""
    done, pending, stamp, added = s.setdefault("achievements", {}), s.setdefault("achv_pending", []), int(now.timestamp()), []
    for i in dict.fromkeys(int(x) for x in ids if x):
        if str(i) in done:
            continue
        before = 0 if silent else total_point(design, s)
        done[str(i)] = stamp
        added.append(i)
        if not silent:                                                               # 客户端只在当前分数等于 v1 时才更新，要按顺序
            pending.append({"t": ACHIEVED, "id": i, "v1": stamp})
            after = total_point(design, s)
            if after != before:
                pending.append({"t": POINT, "id": i, "v1": before, "v2": after})
    reset, notes, changes = rules()["reset"], s.setdefault(NT.KEY, {}), []
    if added:
        count(s, now, {"daily_achievement": sum(i in reset["d_"] for i in added), "weekly_achievement": sum(i in reset["w_"] for i in added)})
    for i in added:
        if notification_of(design, i) and reward_of(design, i):
            changes += NT.add(notes, notification_of(design, i), stamp)
    return added, changes


def settle(design, s, now, power=int, silent=False):
    """结算一次（见文件开头）。silent：登录时的同步，只记账不弹横幅，顺便把通知和没领的对齐。返回通知的变更。"""
    _roll(s, now)
    _absorb(design, s, now)
    changes = _tidy(design, s, [p["id"] for p in s.get("achv_pending") or [] if p.get("t") == EXPIRED])
    for _ in range(3):                                                               # 达成一条会推进「达成了几条」的计数，再看一遍
        now_at = progress(design, s, power)
        done = s.get("achievements") or {}
        added, notes = grant(design, s, now, [i for i, (n, need) in now_at.items() if need and n >= need and str(i) not in done], silent)
        changes += notes
        if not added:
            break
    if silent:
        notes = s.setdefault(NT.KEY, {})
        for i in unclaimed(design, s):
            changes += NT.add(notes, notification_of(design, i), int(now.timestamp())) if notification_of(design, i) else []
        changes += _tidy(design, s, design.table("achievement"))
    shown, done = s.setdefault("achv_pct_snapshot", {}), s["achievements"]
    for i, (n, need) in now_at.items():
        percent = 100 if str(i) in done else min(99, max(0, n) * 100 // need) if need else 0
        if need and shown.get(str(i)) != percent:
            shown[str(i)] = percent
            if not silent:
                s["achv_pending"].append({"t": PERCENT, "id": i, "v1": percent})
    return changes


def books(ctx):
    """这次请求里计数和达成的工作副本。"""
    return {key: ctx.state(key) for key in KEYS if ctx.state(key) is not None}


def run(ctx, silent=False):
    """在请求里结算一次，通知的变更发给客户端。返回结算后的存档视图。"""
    s = {**ctx.session, **books(ctx)}
    changes = settle(ctx.design, s, ctx.clock.now(), lambda: ST.recent(ctx), silent)
    _publish(ctx, s, changes)
    return s


def achieve(ctx, ids):
    """直接达成这些成就（关卡和塔的评价星），通知的变更发给客户端。"""
    s = {**ctx.session, **books(ctx)}
    _publish(ctx, s, grant(ctx.design, s, ctx.clock.now(), ids)[1])


def record(ctx, fn, *args):
    """在请求里记数：fn(存档视图, 现在, …)，count 或者 raid。"""
    s = books(ctx)
    fn(s, ctx.clock.now(), *args)
    for key, value in s.items():
        ctx.put(key, value)


def _publish(ctx, s, changes):
    for key in KEYS:
        if key in s:
            ctx.put(key, s[key])
    if changes and ctx.session.get(NT.SYNCED):
        ctx.send(C_NOTIFICATION, u32=[[NT.UPDATE], [0]], u64=[[0]], strs=[[NT.update_json(changes)]])


def claimed(ctx, ids):
    """这些成就的报酬刚领走：摘掉通知。"""
    s = {**ctx.session, **books(ctx)}
    _publish(ctx, s, _tidy(ctx.design, s, ids))
