"""按自己的实力凑出来的对手队伍（原版是别的玩家的队伍）：試練の道、武術大会用。纯函数。

自定的：随机几个不同的可用角色，装备、导力器、クオーツ照自己的一个角色按比例缩，再挑阶和等级，让战斗评价接近目标。
"""
from . import kizuna

MIN_RARITY = 4
ATTRS = {"hp": 2, "str": 6, "def": 7, "ats": 8, "adf": 9, "spd": 10}


def score(sheet, kit):
    attrs = sheet.sheet(kit["role"], kit["plate"]).attrs
    return kizuna.score({key: int(attrs[a]) for key, a in ATTRS.items()})


def team_score(scores):
    """客户端显示的一队战力：最高的一个，加上别人的十分之一。"""
    return max(scores) + (sum(scores) - max(scores)) // 10


def lines(design):
    """能当敌人的角色：{(角色组, 装扮): [从 ★4 起的各阶]}。"""
    levels, out = design.table("level"), {}
    for rid, row in sorted(design.table("role").items()):
        if row["_craftGroup"] and row["_avatarId"] and not row["_nonRegular"] and row["_rarity"] >= MIN_RARITY and row["_levelGroup"] in levels:
            out.setdefault((row["_roleGroup"], row["_avatarId"]), []).append(rid)
    return {key: sorted(rids, key=lambda r: (design.row("role", r)["_rarity"], levels[design.row("role", r)["_levelGroup"]]["_lvMin"], r)) for key, rids in out.items()}


def _enemy(design, crafts, rid, lv, uid, model, rate):
    """rid 这个角色 lv 级，装备等级、导力器、クオーツ照 model（自己的一个角色的 RoleData）的 rate 倍。"""
    row = design.row("role", rid)
    data = {"id": rid, "uid": uid, "level": lv, "equipment": [row["_weapon"], row["_armor"], 0], "equipment_lv": [int(n * rate) for n in model.get("equipment_lv", (0, 0, 0))],
            "orbment": [int(n * rate) for n in model.get("orbment", (0,) * 7)], "locked": False, "faction": 0, "avatar": {str(row["_avatarId"]): 0},
            "quartz": [iid if i <= 6 * rate else 0 for i, iid in enumerate(model.get("quartz", (0,) * 7))]}
    group = row["_craftGroup"]
    return {"role": data, "plate": None, "lines": [], "book": {str(group): {"craft_group": group, "crafts": crafts.taught(group)}}}


def _fit(design, sheet, crafts, rids, uid, model, target, rate):
    """这个角色的哪一阶、哪一级最接近 target：先找满级够得着的最低一阶，再在里面找等级。"""
    def make(rid, lv):
        kit = _enemy(design, crafts, rid, lv, uid, model, rate)
        return score(sheet, kit), kit

    def bounds(rid):
        group = design.row("level", design.row("role", rid)["_levelGroup"])
        return group["_lvMin"], group["_lvMax"]

    rid = next((r for r in rids if make(r, bounds(r)[1])[0] >= target), rids[-1])
    low, high = bounds(rid)
    while low < high:
        middle = (low + high) // 2
        low, high = (low, middle) if make(rid, middle)[0] >= target else (middle + 1, high)
    return make(rid, low)


def pick(known, rng, size=4):
    """随机几个不同的角色，每个是 lines() 里的一条。"""
    groups = sorted({group for group, _ in known})
    return [known[rng.choice(sorted(key for key in known if key[0] == group))] for group in rng.sample(groups, min(size, len(groups)))]


def team(design, sheet, crafts, known, own, power, cap, prefix, rng, size=4):
    """一队对手 [(战斗评价, kit)]。known：lines() 的结果；own：自己的 [(战斗评价, RoleData)]，目标是它们的平均 × power；cap：最高几星；uid 是 prefix-1、-2…"""
    base, out = sum(n for n, _ in own) / len(own), []
    for i, line in enumerate(pick(known, rng, size), 1):
        rids = [r for r in line if design.row("role", r)["_rarity"] <= cap] or line[:1]
        out.append(_fit(design, sheet, crafts, rids, "%s-%d" % (prefix, i), rng.choice(own)[1], base * power, power))
    return out
