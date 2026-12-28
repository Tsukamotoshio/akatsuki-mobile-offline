"""PC 版后期的活动副本（オリビエからの挑戦状 – 人魚の夢と儚き願い）和クオーツの宝物庫：楼层怎么对、敌人的编成、掉落、名字。pc_dungeon.py 用。

  - 难度 → 楼层：难度 2906–3000、2101–2307 和楼层 59009–59617 按顺序一一对上（普通层、头目层一对；59064–59069 是重复的一份）。レンのハロウィンパーティー（59015）只有一层、没有敌人，不收。
  - 敌人 → 战斗角色：每个活动在 PC 的 role 表里有一段连着的行（rules/pc_event_dungeons.json 的 roles、top），头目在第一行，别的按地图上的模型认。
    这一段里没在地图上出现的是随从：每战带两个。随从带几个读不到，自定。
  - 手游改过一部分同号的角色（模型）和礼盒，所以这批角色和礼盒都换成新号（ROLE_BASE + PC 的号）。
  - 等级：推荐战力 15000 以下照旧 ÷130。再往上的除出来太高，照攻略 wiki 留言记的敌人 HP（中級约 8 万）和写死数值的那一套反推：16000 是 60，70000 是 125，中间按比例。
  - 掉落：和角色同号的礼盒；最后几个活动没有礼盒，还有的过滤完是空的，都用前面活动同一个位置的（GIFTS_LIKE）。只搬货币和手游有的物品：
    活动徽章和代币、遊撃士・剣の推薦状（攒着换角色用，手游没有换的地方）、内容不在表里的抽取组都不掉。
"""
import json
import os
import re

RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rules", "pc_event_dungeons.json")
with open(RULES, encoding="utf-8") as _f:
    EVENTS = json.load(_f)["events"]
ORDER = [*range(2906, 3001), *range(2101, 2308)]
FLOORS = [*((n, n + 1) for n in range(59009, 59015, 2)), (59015,), *((n, n + 1) for n in (*range(59016, 59064, 2), *range(59070, 59617, 2)))]
PAIRS = dict(zip(ORDER, FLOORS, strict=True))
DUNGEONS = {e["event"]: {s: PAIRS[s] for s in range(e["first"], e["first"] + e["tiers"])} for e in EVENTS}
BANNERS = {e["event"]: e["banner"] for e in EVENTS if "banner" in e}
OWNER = {s: e for e in EVENTS for s in range(e["first"], e["first"] + e["tiers"])}
QUARTZ = 116                                                                 # クオーツの宝物庫
LINES, BANNER = 5, 5101                                                                # 手游的「探索地」通用横幅。PC 的活动共用几个横幅号，手游里的图多半写着别的活动名
DUNGEONS[QUARTZ] = {3801 + i: (32009 + i * 2, 32010 + i * 2) for i in range(7)}          # 地 水 火 風 時 空 幻
QUARTZ_ROLES = range(110601, 110636)
ROLE_BASE = 50_000_000
ESCORTS, LONGEST, SET = 2, 10, 8                                              # 随从几个；一套角色最多几个；后期活动一套是 8 个
GIFTS_LIKE, GIFT_SLOTS = 902161, 25
TOKEN, SAVED_UP = 0, 1077                                                    # item._class：代币；遊撃士・剣の推薦状
CURRENCY, ITEM, COLUMNS = 1, 2, ("_typeData", "_pidData", "_amountData")                             # giftbox._typeData
TEXTS, NAMES, EACH = 120000, 3, 10                                                # 新文本的起始号；每个活动 EACH 个：名字、说明两段、各难度
QUARTZ_REWARDS = "【獲得アイテム】\n対応属性のクオーツ2・3・4\nミラ\nセピス", "【獲得道具】\n對應屬性的迴路2、3、4\n米拉\n耀晶片"
QUARTZ_ZH, ELEMENTS = "迴路的寶物庫", "地水火風時空幻"


def level(power):
    power = int(power.rstrip("+"))
    return power // 130 if power <= 15000 else 60 + (power - 16000) * 65 // 54000


def skin(pc, role):
    return pc["role_model_info"][pc["role"][role]["_modelInfo"]]["_battleModel"].split("/")[0]


def cast(pc, start):
    """从 start 起连着的一段角色：同一套数值（都随等级长，或者都写死）。"""
    fixed, out = pc["role"][start]["_hpr"] == 0, []
    while len(out) < LONGEST and (row := pc["role"].get(start + len(out))) and (row["_hpr"] == 0) == fixed:
        out.append(row["_id"])
    return out


def usable(row):
    """不是演出用的（HP 几百万、成长 999）。"""
    return row["_hpr"] < 900 and row["_hp"] < 3000000


def battles(pc, floors):
    """{难度: {敌人组: 编成}}，floors = {难度: {PC 敌人组}}。"""
    out = {}
    for event in EVENTS:
        sections = [s for s in range(event["first"], event["first"] + event["tiers"]) if s in floors]
        shown = {pc["mob_group"][g]["_skin"] for s in sections for g in floors[s]}
        for s in sections:
            line = cast(pc, event["top"] if s - event["first"] == 3 else event["roles"])
            escorts = [r for r in line[1:] if skin(pc, r) not in shown and usable(pc["role"][r])]
            out[s] = {}
            for n, g in enumerate(sorted(floors[s])):
                mob = pc["mob_group"][g]
                lead = line[0] if mob["_mobClass"] >= 2 else next((r for r in [*line[1:], line[0]] if skin(pc, r) == mob["_skin"]), None)
                if lead is None:
                    raise SystemExit("活动 %s 的敌人组 %s 找不到角色：%s" % (event["event"], g, mob["_skin"]))
                with_it = [escorts[(n + i) % len(escorts)] for i in range(min(ESCORTS, len(escorts)))]
                out[s][g] = {"enemies": [[ROLE_BASE + r, 1] for r in (lead, *with_it)], "lv": level(pc["dgn_section_info"][s]["_suggestPower"]), "gift": True}
    return out


def gift(pc, mobile, role):
    """PC 的这个角色掉的礼盒，换成手游有的物品。"""
    slots = usable_gifts(pc, mobile, role) or usable_gifts(pc, mobile, GIFTS_LIKE + position(role))
    slots += [(0, 0, 0)] * (GIFT_SLOTS - len(slots))
    return {"_id": ROLE_BASE + role, **{c: list(values) for c, values in zip(COLUMNS, zip(*slots))}}


def usable_gifts(pc, mobile, source):
    slots, row = [], pc["giftbox"].get(source) or dict.fromkeys(COLUMNS, ())
    for kind, item, n in zip(*(row[c] for c in COLUMNS)):
        if kind == CURRENCY or kind == ITEM and same_item(pc, mobile, item):
            slots.append((kind, item, n))
    return slots


def position(role):
    """角色在自己活动那一段里是第几个：写死数值的一套接在后面。"""
    for e in EVENTS:
        for start, shift in ((e.get("top", 1 << 30), SET), (e["roles"], 0)):
            if start <= role < start + LONGEST:
                return (role - start) % SET + shift
    raise SystemExit("角色不属于任何活动：%s" % role)


def ported(role):
    return ROLE_BASE < role < ROLE_BASE + 1_000_000


def same_item(pc, mobile, item):
    """手游有同名的，而且用得上。"""
    if item == SAVED_UP:
        return False
    ours, theirs = mobile["item"].get(item), pc["item"].get(item)
    return bool(ours and theirs) and ours["_class"] != TOKEN and mobile["text"].get(ours["_itemName"], {}).get("_text") == pc["text"].get(theirs["_itemName"], {}).get("_text")


def names(pc, mobile, event, index):
    """一个活动的文本 → ({event_dungeon 的列: 号}, {难度: 号}, [(号, 日文, 中文)])"""
    base = TEXTS + index * EACH
    row = pc["event_dungeon"][event]
    number = pc["dgn_instance_info"][row["_instanceId"]]["_instNameId"]
    name = pc["text"][number]["_text"].strip()
    known = {QUARTZ: QUARTZ_ZH, **{e["event"]: e["zh"] for e in EVENTS if "zh" in e}}
    zh = known.get(event) or mobile["text_zh"][number]["_text"]
    out = [(base, name, zh), (base + 1, "期間限定\nイベント探索地\n" + name, "期間限定\n活動探索地\n" + zh)]
    sections = {}
    for n, s in enumerate(DUNGEONS[event]):
        tier = re.search(r"-?(初級|中級|上級|究極|煉獄)?$", pc["text"][pc["dgn_section_info"][s]["_secNameId"]]["_text"])[0]
        sections[s] = base + NAMES + n
        out.append((sections[s], "%s属性%s" % (ELEMENTS[n], name), "%s屬性%s" % (ELEMENTS[n], zh)) if event == QUARTZ else (sections[s], name + tier, zh + tier))
    return {"_name": base, "_desc1": base + 1, "_desc2": base + 2}, sections, out


def taken(rows, *tables):
    """新文本里手游已经用了的号。"""
    return sorted({r["_id"] for r in rows for t in tables if r["_id"] in t})


def listed(title, names):
    """说明框放得下 LINES 行：只差★数的并成一行（★2/3/4），还多就不写标题。"""
    same = {}
    for name in names:
        same.setdefault(re.sub(r"★\d", "★", name), []).append(name)
    lines = [re.sub(r"★\d", "★" + "/".join(re.search(r"★(\d)", n)[1] for n in some), some[0]) if len(some) > 1 else some[0] for some in same.values()]
    return "\n".join(lines if len(lines) >= LINES else [title, *lines])


def reward_text(mobile, gifts):
    """副本说明的第二段：能拿到什么。"""
    items = sorted({i for g in gifts for kind, i in zip(g["_typeData"], g["_pidData"]) if kind == ITEM})
    lines = [[t[mobile["item"][i]["_itemName"]]["_text"] for i in items] for t in (mobile["text"], mobile["text_zh"])]
    return listed("【獲得アイテム】", lines[0]), listed("【獲得道具】", lines[1])
