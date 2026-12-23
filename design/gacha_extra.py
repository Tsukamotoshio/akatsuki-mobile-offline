"""补缺的卡池组：wiki 逐期横幅上有、gacha 表里没有对应组的卡池（角色数据都在，只缺「谁和谁在一个池里」），按同类的池补出来，写进 data/design/gacha_JAPAN.json。

补法（自定，原来的组成已无从查证）：
  - UP 池（组号 31000 起）：每个角色一个单 UP 的组，照日期最近的单 UP 组抄一份，把 UP 角色换成它，权重不变；它原来就在池里的那一格去掉；
  - BOX 池（组号 32000 起）：现有的 46 个「最高稀有度只有一个角色」的组除了头奖完全一样，照抄一份只换头奖；
  - 角色取 ★5 的那一行；没有 ★5 行的（クロガネみっしぃ 只有 ★6）、没有战技或招募卡面的、设计数据里没有的角色不补。
组号记在 gacha_extra_ids.json（种类 → {角色号: 组号}，提交进仓库）：发过的号不变，新补的接在后面（存档和排期配置按卡池号记）。运行后接着跑 gacha_covers.py（它补卡池行、配封面，并把 gacha_JAPAN 一起写进设计包），服务器和客户端的表才一致；
重新跑过 export.py 的话要从这里重跑。
用法：python tools/jp_mobile/design/gacha_extra.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
UP_FIRST, BOX_FIRST, END = 31000, 32000, 33000
IDS = os.path.join(HERE, "gacha_extra_ids.json")
ROW_IDS = 100                                       # 行号 = 组号 × 100 + 第几行，和原表一样


def is_extra(row):
    return UP_FIRST <= row["_gachaGroupId"] < END


def playable(design, role):
    """有战技、有招募卡面：只在剧情里出场的角色（アーサー・スパイアー）两样都没有。"""
    info = design.row("role_model_info", role["_modelInfo"])
    return bool(role["_craftGroup"] and info and info["_charGachaCard"])


def missing(items, banners, periods):
    """横幅上有、没有对应组的名字 → {"up" / "box": [(最早的日期, 名字)]}，按日期排。periods 是 services/original_periods 模块。"""
    matcher, first = periods.Matcher(items), {"up": {}, "box": {}}
    for b in banners:
        kind = "box" if periods.BOX in b["column"] else "up"
        for name in matcher.groups_of(b)[1]:
            name = name.replace(periods.BOX_MARK, "")
            first[kind][name] = min(b["start"], first[kind].get(name, b["start"]))
    return {kind: sorted((day, name) for name, day in found.items()) for kind, found in first.items()}


def pick_role(name, roles, used, same_name):
    """名字 → ★5 的角色号；几个都对得上时用池里出现过的。roles：{角色号: 名字}（只有 ★5 的行），used：池里出现过的角色号。没有返回 None。"""
    found = [rid for rid, n in sorted(roles.items()) if same_name(n, name)]
    return next((rid for rid in found if rid in used), found[0] if found else None)


def copy_group(rows, group, old, new):
    """照 rows（一个组的全部行）抄一份成组 group：old 角色换成 new，new 原来在池里的格子清空。"""
    out = []
    for n, row in enumerate(sorted(rows, key=lambda r: r["_id"]), 1):
        roles = [new if rid == old else 0 if rid == new else rid for rid in row["_role"]]
        ratios = [0 if rid == new else ratio for rid, ratio in zip(row["_role"], row["_roleRatio"])]
        out.append(dict(row, _id=group * ROW_IDS + n, _gachaGroupId=group, _role=roles, _roleRatio=ratios))
    return out


def nearest(items, day, days):
    """日期离 day 最近的单 UP 组（同样近的取组号小的；FES 的池子组成特殊，不用）。days：日期 → 天数。"""
    return min((it for it in items if it["kind"] == "single_up" and it["date"] and "FES" not in it["column"]), key=lambda it: (abs(days(it["date"]) - days(day)), it["id"]))


def group_id(ids, kind, role):
    """这个角色的组号；没发过的取这一段里最大的号 + 1，记进 ids。"""
    book, first = ids.setdefault(kind, {}), UP_FIRST if kind == "up" else BOX_FIRST
    return book.setdefault(str(role), max(book.values(), default=first) + 1)


def build(rows, items, wanted, roles, catalog, ids):
    """→ (新行, [(组号, 种类, 名字, 照抄的组)], [补不了的名字])。rows 是合并后的 gacha 表（不含上一次补的）；ids 是发过的组号，会加上新的。"""
    groups = {}
    for r in rows:
        groups.setdefault(r["_gachaGroupId"], []).append(r)
    used = {rid for g, rs in groups.items() if g >= catalog.FIRST_GROUP for r in rs for rid in r["_role"] if rid}
    boxes = [it for it in items if it["kind"] == "no_up" and len(it["cast"]) == 1]
    out, made, skipped = [], [], []
    for kind in ("up", "box"):
        done = set()
        for day, name in wanted[kind]:
            role = pick_role(name, roles, used, catalog.same_name)
            if role is None:
                skipped.append(name)
            elif role not in done:                             # wiki 对同一个角色有几种写法
                done.add(role)
                source = nearest(items, day, catalog._day) if kind == "up" else boxes[-1]
                old = source["up"][0] if kind == "up" else source["cast"][0]
                group = group_id(ids, kind, role)
                out += copy_group(groups[source["group"]], group, old, role)
                made.append((group, kind, name, source["group"]))
    return out, made, skipped


def main():
    sys.path.insert(0, ROOT)
    from server.data import Design
    from server.services import gacha_catalog, original_periods
    path = os.path.join(DATA, "design", "gacha_JAPAN.json")
    with open(path, encoding="utf-8") as f:
        kept = [r for r in json.load(f) if not is_extra(r)]
    design = Design()
    table = design.table("gacha")
    for rid in [i for i, r in table.items() if is_extra(r)]:       # 上一次补的不参与
        del table[rid]
    wiki, banners = ([json.load(open(os.path.join(DATA, n), encoding="utf-8")) for n in ("gacha_wiki.json", "gacha_banners.json")])
    items = gacha_catalog.build(design, wiki, banners)
    roles = {rid: gacha_catalog.role_name(design, rid) for rid, r in design.table("role").items() if r["_rarity"] == 5 and playable(design, r)}
    with open(IDS, encoding="utf-8") as f:
        ids = json.load(f)
    rows, made, skipped = build(list(table.values()), items, missing(items, banners, original_periods), {k: v for k, v in roles.items() if v}, gacha_catalog, ids)
    with open(IDS + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(ids, f, indent=1)
        f.write("\n")
    os.replace(IDS + ".tmp", IDS)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(kept + rows, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(path + ".tmp", path)
    for group, kind, name, source in made:
        print("%d %s %s（照 %d）" % (group, kind, name, source))
    print("补出 %d 个组、%d 行；没有角色数据的 %d 个：%s" % (len(made), len(rows), len(skipped), "、".join(skipped)))


if __name__ == "__main__":
    main()
