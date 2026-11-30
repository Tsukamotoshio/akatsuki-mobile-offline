"""地城里的宝箱（6d）：开出什么、BC 水位、放进リュック。纯函数。

开出什么（用户 2026-11-24 定：有依据的照 wiki，查不到的自定）：
  1. rules/dungeon_chests.json 的 chests（「楼层名/uid」）、salvage（salvage_group）配了的照配；
  2. 都没配的（自定）：副本难度（dgn_section_info._difficulty 1–3）高一档的七曜石包，giftbox 5004 / 5005 / 5006，最高 5006。
每开一个宝箱再掷一次少量无偿 BC（自定，水位）：起始 10%，每次没中 +5%，中了回到 10%，连续 18 次不中第 19 次必中；中了给 10 无偿 BC。
  水位（连续没中的次数）存档键 dungeon_bc_water，跨副本、跨天保留。
探索中得到的物品进リュック（bag.grant 的 in_dungeon），リュック放不下的那件拿不到（原版）；货币直接入账。
要钥匙的宝箱（salvage_group._prepareTrigger 不为 0）还没做（6d 后面），调用方先挡掉。
"""
import copy
import json
import os

from . import bag as B
from . import currency as CUR

RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "dungeon_chests.json")
SEPITH_BOXES = (5004, 5005, 5006)                    # 难度 1 / 2 / 3 的七曜石包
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


def chest(configured, rewards, floor, uid, salvage, difficulty):
    """宝箱里的东西 {"currency": {种类: 数}, "items": {物品: 数}}（不含 BC 水位那份）。"""
    entry = (configured.get("chests") or {}).get("%s/%s" % (floor, uid)) or (configured.get("salvage") or {}).get(str(salvage))
    if entry:
        return {"currency": _counts(entry.get("currency")), "items": _counts(entry.get("items"))}
    box = SEPITH_BOXES[min(max(int(difficulty), 1) + 1, len(SEPITH_BOXES)) - 1]
    got = rewards.resolve(box, force=1) or {}
    return {"currency": dict(got.get("currency") or {}), "items": dict(got.get("items") or {})}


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
                 "backpack_buys": s.get("backpack_buys")}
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
