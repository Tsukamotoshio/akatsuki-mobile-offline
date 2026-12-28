"""地城里的宝箱（6d）：开出什么、BC 水位、放进リュック。纯函数。

开出什么（用户 2026-11-24 定：有依据的照 wiki，查不到的自定；2026-11-30 定按宝箱分档）：
  1. rules/dungeon_chests.json 的 chests（「楼层名/uid」）、salvage（salvage_group）配了的照配；
  2. 都没配的按档：要钥匙的（salvage_group._prepareTrigger 不为 0）是 keyed 档，其余按模型（_skin）查 tiers；
     这一档 pools 里的奖励组全部发，每组按副本难度（dgn_section_info._difficulty 1–3）取一个。档位和组都在数据里，见那个文件的说明。
破坏箱（Kind 6）给 break_box 的组（副本难度本档的七曜石包）；data/dungeon_floors.json 的 boxes 写了礼盒的箱子给那个。
每开一个宝箱、打碎一个破坏箱再掷一次少量无偿 BC（自定，水位）：起始 10%，每次没中 +5%，中了回到 10%，连续 18 次不中第 19 次必中；中了给 10 无偿 BC。
  水位（连续没中的次数）存档键 dungeon_bc_water，跨副本、跨天保留。
探索中得到的物品进リュック（bag.grant 的 in_dungeon），リュック放不下的那件拿不到（原版）；货币直接入账。
要钥匙的宝箱（salvage_group._prepareTrigger 不为 0）：开箱条件是那个触发器的物品条件（「持有某物品 ≥ N」），开的时候扣掉这些物品
（钥匙是消耗品，wiki：みっしぃの秘境(LE)の鍵 一把开一个）。客户端没钥匙时自己弹提示、不发交互；服务器再查一次，不够就什么都不做。
"""
import copy
import json
import os

from . import bag as B
from . import currency as CUR

RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "dungeon_chests.json")
KEYED = "keyed"
GOLD = ("high", KEYED)                                       # 算「金宝箱」的档位
FORCE = {"giftbox": 1, "itemdrop": 0}               # rewards.resolve 的 force
WATER = "dungeon_bc_water"
BC_START, BC_STEP, BC_PITY, BC_AMOUNT = 10, 5, 18, 10
_cache = {}


def rules(path=None):
    path = path or RULES_PATH
    if path not in _cache:
        with open(path, encoding="utf-8") as f:
            _cache[path] = json.load(f)
    return _cache[path]


def _counts(d):
    return {int(k): int(v) for k, v in (d or {}).items()}


def keys(design, salvage_row):
    """开这个宝箱要扣的物品 [(物品, 背包, 数)]：_prepareTrigger 的物品条件，同一物品同一背包的合计。不要钥匙的是 []。
    背包（_cItemNBackpack）0 = 哪里都算，否则是服务端背包种类（1 = リュック），客户端 CheckItemCondition 只数那个包。"""
    row = design.row("trigger", salvage_row.get("_prepareTrigger") or 0)
    if not row or not row.get("_cItemEnabled"):
        return []
    need = {}
    for n in (1, 2, 3):
        if row["_cItem%dId" % n] > 0 and row["_cItem%dVal" % n] > 0:
            key = (row["_cItem%dId" % n], row.get("_cItem%dBackpack" % n) or 0)
            need[key] = need.get(key, 0) + row["_cItem%dVal" % n]
    return [(iid, bp, n) for (iid, bp), n in sorted(need.items())]


def _key_recs(s, iid, bp, equipped):
    return [r for k, r in sorted((s.get("items") or {}).items(), key=lambda kr: kr[1]["slot"])
            if B.key_iid(k) == iid and r["slot"] not in equipped and (not bp or B.bag_of(r, equipped) == bp)]


def start_items(configured, section):
    """进这个难度时给的物品（rules 的 start）。"""
    return _counts((configured.get("start") or {}).get(str(section)))


def take_keys(s, needed, equipped=()):
    """扣钥匙：全部够才扣（只数、只扣条件指定的那个包），返回 (扣成没有, [背包变化])。不够时 s 不动。"""
    if any(sum(r["a"] for r in _key_recs(s, iid, bp, equipped)) < n for iid, bp, n in needed):
        return False, []
    changes = []
    for iid, bp, n in needed:
        for rec in _key_recs(s, iid, bp, equipped):
            used = min(n, rec["a"])
            changes += B.take_slot(s, rec["slot"], used, equipped)[1]
            n -= used
            if n <= 0:
                break
    return True, changes


def anchor_chests(design, configured, data, run, rng):
    """这一局当前这层的锚点上刷哪些宝箱：[[uid（= 锚点 uid）, 2, salvage 号, 模型, []]]。头目层（最后一层）不刷。
    规则见 rules/dungeon_chests.json 的说明。"""
    if run["floor"] >= len(run["floors"]) - 1:
        return []
    anchors = [it for it in (data["floors"].get(run["floors"][run["floor"]]) or {}).get("interacts", ()) if it[1] == 7]
    entry = (configured.get("anchors") or {}).get(str(run["section"]))
    if entry:
        count = min(int(entry.get("count", len(anchors))), len(anchors))             # 不写 count = 每个锚点都刷
        picked = sorted(rng.sample(anchors, count), key=lambda it: it[0])
        return [[it[0], 2, int(entry["salvage"]), it[3], []] for it in picked]
    if int(run["section"]) >= configured.get("anchors_empty_from", 1 << 30):
        return []
    rows, listed = design.table("salvage_group"), set(configured.get("salvage") or {})
    out = []
    for it in anchors:
        model = (configured.get("anchor_models") or {}).get(it[3], it[3])
        sid = min((i for i, r in rows.items() if r.get("_skin") == model and not r.get("_prepareTrigger") and str(i) not in listed), default=None)
        if sid is not None:
            out.append([it[0], 2, sid, model, []])
    return out


def tier(configured, salvage_row):
    """宝箱的档位：要钥匙的是 KEYED，其余按模型；模型没配的返回 None。"""
    if salvage_row.get("_prepareTrigger"):
        return KEYED
    return (configured.get("tiers") or {}).get(salvage_row.get("_skin") or "")


def _add(out, got):
    for kind in out:
        for k, v in (got.get(kind) or {}).items():
            out[kind][k] = out[kind].get(k, 0) + v


def roll_group(rewards, group, difficulty):
    """一个奖励组配置（{"table", "by_difficulty"}）按难度抽 → {"currency", "items"}。"""
    out = {"currency": {}, "items": {}}
    _add(out, rewards.resolve(group["by_difficulty"][min(max(int(difficulty), 1), 3) - 1], force=FORCE[group["table"]]) or {})
    return out


def break_box(configured, rewards, difficulty, gift=None):
    """破坏箱里的东西和给客户端显示用的 giftbox 号：(got, 显示的组)。gift：这个箱子自己的礼盒。"""
    if gift:
        return roll_group(rewards, {"table": "giftbox", "by_difficulty": [gift] * 3}, 1), gift
    group = configured["break_box"]
    return roll_group(rewards, group, difficulty), group["by_difficulty"][min(max(int(difficulty), 1), 3) - 1]


def chest(configured, rewards, floor, uid, salvage, salvage_row, difficulty, rng):
    """宝箱里的东西 {"currency": {种类: 数}, "items": {物品: 数}}（不含 BC 水位那份）。货币的数写成几个的，抽一个；pick 是几份里抽一份，one 是几件物品里抽一件。没配也分不出档的是空的。"""
    entry = (configured.get("chests") or {}).get("%s/%s" % (floor, uid)) or (configured.get("salvage") or {}).get(str(salvage))
    if entry and "pick" in entry:
        entry = rng.choice(entry["pick"])
    if entry:
        if "one" in entry:
            return {"currency": {}, "items": {int(rng.choice(entry["one"])): 1}}
        return {"currency": {int(k): rng.choice(v) if isinstance(v, list) else int(v) for k, v in (entry.get("currency") or {}).items()}, "items": _counts(entry.get("items"))}
    out = {"currency": {}, "items": {}}
    for group in (configured.get("pools") or {}).get(tier(configured, salvage_row)) or ():
        _add(out, roll_group(rewards, group, difficulty))
    return out


def bc_roll(s, rng):
    """掷一次少量无偿 BC，改 s[WATER]。返回给的 BC 数（0 = 没中）。"""
    misses = int(s.get(WATER) or 0)
    if misses >= BC_PITY or rng.randrange(100) < BC_START + BC_STEP * misses:
        s[WATER] = 0
        return BC_AMOUNT
    s[WATER] = misses + 1
    return 0


def give(design, s, got, equipped=()):
    """把东西给出去：货币入账，物品进リュック（一件一件试，放不下的那件不给）。
    返回 {"given": 实际给到的 {"currency", "items"}, "changes": 背包变化, "updates": 货币更新}。"""
    rules_ = B.Rules(design)
    given, changes, updates = {"currency": {}, "items": {}}, [], []
    for t, n in sorted(got["currency"].items()):
        before = CUR.get(s, t)
        updates += CUR.grant(s, t, n)[1] if n > 0 else []
        if CUR.get(s, t) > before:                   # 到持有上限的不算给到
            given["currency"][t] = CUR.get(s, t) - before
    for iid, n in sorted(got["items"].items()):
        trial = {"items": copy.deepcopy(s.get("items") or {}), "item_slot_next": int(s.get("item_slot_next") or 1),
                 "backpack_buys": s.get("backpack_buys"), "ship_bonus": s.get("ship_bonus")}
        B.grant(trial, rules_, iid, n, True, None, equipped)
        if B.used(trial, B.BAG_DUNGEON, equipped) > max(B.capacity(s, B.BAG_DUNGEON), B.used(s, B.BAG_DUNGEON, equipped)):
            continue
        changes += B.grant(s, rules_, iid, n, True, None, equipped)
        given["items"][iid] = n
    return {"given": given, "changes": changes, "updates": updates}


def result_json(given):
    """515 的 GiftBoxResultInfo：{"currency": {种类: 数}, "item": {物品: 数}, "role": {}}。"""
    return json.dumps({"currency": {str(k): v for k, v in given["currency"].items()},
                       "item": {str(k): v for k, v in given["items"].items()}, "role": {}}, separators=(",", ":"))
