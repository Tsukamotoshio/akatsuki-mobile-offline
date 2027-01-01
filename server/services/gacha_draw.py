"""扭蛋的抽（PlayerGacha 1 → 2）：校验、算价、扣费、抽、发角色、记账。校验全过才改存档（抛 GachaError 时 s 没动）。
概率在 services/gacha（概率池 draw、BOX 池 draw_box）；清单和同步数据在 services/gacha_pools。

请求 u32 = [池, 抽法 A 单抽 / B 十连, 次数, 保底券类型, 自动补购, 引き直し]。
抽法行（gacha_method）：_priceType 付什么（-1 BC、-2 抽卡券（物品 121）、-4 有偿 BC（只花有偿部分，services/currency）、正数 = 物品 id）、
_priceA / _numberA 单抽的价格和每次抽几个、_priceB / _numberB 十连的、_limitedGroupB 十连有限定格。
  - 池有第二个抽法（_gachaMethod2，如 30374 的 186 号券）：付得起就用它，付不起退回第一个（客户端 UpdateLotteryButton 同样选；旧实现实机核对过）。
  - 单抽按次数收（价格 × 次数 / _numberA，次数 1 – 50）；十连固定 _numberB 个、收 _priceB。_numberA 是 0 的池（30347）没有单抽。
  - 十连限定格：抽法行 _limitedGroupB = 1 且池里有 _limitedSectionCheck 的行时，十连的最后一格只在带标记的行里抽（稀有度按比例列在这些行有的稀有度里分），
    就是 wiki 说的「10 連で ★4 以上 1 体確定」（带标记的行都是 ★4 以上）；没有带标记的行的池（BOX 池 30032 – 30034）每抽独立。（推断，依据见 services/gacha）
  - 教学池（1）不收费（自定：新档没有教学券 106 也要能完成教学，用户 2026-10-30 定）。
  - 每抽一个角色实例（services/role_instances：新角色本体，已有的加複製体，没有转碎片的机制），发完角色栏放不下整个十连就整个不抽（RolesIsOverflow）。
  - BOX 池：箱子里每格有固定份数，一次拿 1 份不放回，抽完这箱（剩余不够这一次）回 GachaNumberError；存档 gacha_box_taken {池: {"档位,角色": 份数}}。
  - 每日特价：池有 _dailyGachaMethod（30374 / 30459 / 30468 / 30471，单抽 125 BC，界面上「1日1回 限定特価」）时，每个业务日第一次单抽（次数 1）按它收，
    记进 gacha_daily（新的一天由模块清掉并推 16）；界面显示的价格就是这个，服务器要一致。
  - 保底券（请求里的保底券类型 1 / 2 / 3，池的 _spTicket4 / 5 / 6 是券的物品 id，如 170「★4以上確定ガチャチケット」、171「★5以上」）：
    用一张券做一次单抽，只在该稀有度以上里抽（比例列照旧归一），不再收别的费用。（自定：原版没查到券和价格的关系，按「券顶替付费、保证稀有度」做。）
  - BOX 最后一个奖励（last_one，7 → 8）：箱子抽空后领一次池的 _lastOne（一个角色，同抽卡发法），记进 gacha_last_one，领了这个池就不再开；
    最后奖励不记进抽卡历史、不计「抽到角色数」类成就（原版没查到，按不算）；
    重置（reset_box，9 → 10）：池有 resetCost（30032 – 30034 的 500 BC）时付 BC 清掉这个池的已抽记录重新开始（自定：不要求抽空，原版没查到）。
  - 另外送的物品（按星级、按抽法）写在 rules/gacha_gifts.json。
  没做：自动补购（请求里的标志，付不起时客户端自己切第二抽法）、引き直し / 预抽（表里没有池用 _pregachaVersion）、进度抽（_progressPrice 全是 0）、
  过去各期卡池十连送的引换券和推薦状（交换屋里已经没有那些券的商品）。
存档键：gacha_draws {池: 已抽次数}、gacha_role_draws {池: {角色: 次数}}（旧实现同名同格式）、gacha_box_taken、gacha_daily [池]、gacha_last_one [池]、
gacha_box_season {按月换箱的池: 抽的是哪一期的箱子}。
"""
import functools
import json
import os
import random
from collections import Counter

from . import bag as B
from . import currency as CUR
from . import gacha as G
from . import gacha_pools as GP
from . import schedule
from .role_data import base_uid
from .role_instances import NEW, add_dupes, grant, slots_left

RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "gacha_gifts.json")
A, B_TEN = 1, 2
MAX_SINGLES = 50
TUTORIAL_BOX = 1
BC, TICKET_ITEM = CUR.BC, 121
# 客户端 GachaErrno
NOT_IN_TIME, WRONG_METHOD, NOT_ENOUGH, WITHDRAW, OVERFLOW, NOT_ALL, WITHOUT_LAST_ONE, NUMBER_ERROR = 1, 2, 3, 6, 7, 8, 9, 11


class GachaError(Exception):
    def __init__(self, errno, why):
        super().__init__(why)
        self.errno = errno


@functools.lru_cache(None)
def gifts():
    """({池: {星级: (物品, 每个角色送几个)}}, {池: {抽法 A / B_TEN: (物品, 每次送几个)}})"""
    with open(RULES, encoding="utf-8") as f:
        rules = json.load(f)
    return ({int(box): {int(rarity): tuple(gift) for rarity, gift in by.items()} for box, by in rules["boxes"].items()},
            {int(box): {{"single": A, "ten": B_TEN}[kind]: tuple(gift) for kind, gift in by.items()} for box, by in rules["pulls"].items()})


def _group_rows(design, s, box):
    unlocked = set(GP.unlocked_rows(design, s))
    return [r for r in design.table("gacha").values()
            if r["_gachaGroupId"] == box["_gachaGroupId"] and (not r["_gachaLocked"] or r["_id"] in unlocked)]


def _method(design, s, box, kind, pulls, equipped):
    """选抽法行并算出 (行, 价格类型, 数量)。第二个抽法付得起就用它。pulls 只有单抽用（十连固定张数）。"""
    rows = [design.row("gacha_method", box[k]) for k in ("_gachaMethod2", "_gachaMethod") if box[k]]
    rows = [r for r in rows if r]
    choices = []
    for row in rows:
        if kind == A:
            if row["_numberA"] <= 0 or pulls % row["_numberA"]:
                continue
            choices.append((row, row["_priceType"], row["_priceA"] * (pulls // row["_numberA"])))
        elif row["_numberB"] > 0:
            choices.append((row, row["_priceType"], row["_priceB"]))
    if not choices:
        raise GachaError(WRONG_METHOD, "池 %s 没有这个抽法" % box["_id"])
    for choice in choices[:-1]:
        if _affordable(s, choice[1], choice[2], equipped):
            return choice
    return choices[-1]


def _price_item(price_type):
    """价格类型 → (货币, 物品)：-1 是 BC（先花无偿），-4 是有偿 BC，-2 是抽卡券，正数是物品。"""
    if price_type == -1:
        return BC, None
    if price_type == -4:
        return CUR.BC_REAL, None
    return None, TICKET_ITEM if price_type == -2 else price_type


def _affordable(s, price_type, amount, equipped):
    cur, item = _price_item(price_type)
    return CUR.can_pay(s, [(cur, amount)]) if cur else B.count(s, item, equipped) >= amount


def draw(design, s, box_id, kind, number, now, day, rng=random, sp_ticket=0):
    """抽。sp_ticket：保底券类型（1 ★4 以上、2 ★5 以上、3 ★6）。
    返回 {"rolled": [角色], "uids": [实例], "new_roles": [本体新发的], "changes": 背包变化, "updates": 货币更新, "daily": 用了每日特价}。"""
    if kind not in (A, B_TEN) or (kind == A and not 1 <= number <= MAX_SINGLES):
        raise GachaError(WRONG_METHOD, "抽法 %s 次数 %s 不对" % (kind, number))
    if box_id in GP.stale_boxes(design, s, day):                  # 卡池界面一直开着跨了月：清单没重新取，先换成新的一箱
        GP.forget(s, box_id)
    box = design.row("gacha_box", box_id)
    if not box or box_id not in GP.valid_ids(design, s, now, day):
        raise GachaError(NOT_IN_TIME, "池 %s 现在不开" % box_id)
    equipped = B.equipped_slots(s.get("orbments"))
    free = box_id == TUTORIAL_BOX
    min_rarity, daily = 0, False
    if sp_ticket:
        item = box["_spTicket%d" % (3 + sp_ticket)] if sp_ticket in (1, 2, 3) else 0
        if not item or kind != A or number != 1 or box["_boxType"] != GP.PROBABILITY:
            raise GachaError(WRONG_METHOD, "池 %s 不能用保底券 %s" % (box_id, sp_ticket))
        method = design.row("gacha_method", box["_gachaMethod"])
        price_type, amount, pulls, min_rarity = item, 1, 1, 3 + sp_ticket
        if not _affordable(s, price_type, amount, equipped):
            raise GachaError(NOT_ENOUGH, "没有保底券 %s" % item)
    elif free:
        method = design.row("gacha_method", box["_gachaMethod"])
        pulls = number if kind == A else method["_numberB"]
        price_type = amount = 0
    elif kind == A and number == 1 and box["_dailyGachaMethod"] and box_id not in (s.get("gacha_daily") or []):
        method = design.row("gacha_method", box["_dailyGachaMethod"])             # 每天第一次单抽收特价，界面上也是这个价
        price_type, amount, pulls, daily = method["_priceType"], method["_priceA"], 1, True
        if not _affordable(s, price_type, amount, equipped):
            raise GachaError(NOT_ENOUGH, "付不起")
    else:
        method, price_type, amount = _method(design, s, box, kind, number, equipped)
        pulls = number if kind == A else method["_numberB"]
        if not _affordable(s, price_type, amount, equipped):
            raise GachaError(NOT_ENOUGH, "付不起")
    rows = _group_rows(design, s, box)
    by_rarity, by_pull = gifts()
    rolled, taken, extra = [], None, Counter()
    if box["_boxType"] == GP.PROBABILITY:
        slots = G.pool(rows)
        if min_rarity:
            slots = {r: v for r, v in slots.items() if r >= min_rarity}
        limited = G.pool(rows, limited_only=True) if kind == B_TEN and method["_limitedGroupB"] else {}
        try:
            for i in range(pulls):
                rarity, rid = G.draw(box, limited if limited and i == pulls - 1 else slots, rng)
                rolled.append(rid)
                item, n = by_rarity.get(box_id, {}).get(rarity, (0, 0))
                extra[item] += n
        except ValueError as e:
            raise GachaError(WRONG_METHOD, str(e))
    else:
        stock = G.box_stock(rows)
        taken = dict((s.get("gacha_box_taken") or {}).get(str(box_id)) or {})
        done = {tuple(map(int, k.split(","))): n for k, n in taken.items()}
        left = sum(stock.values()) - sum(done.values())
        if box["_boxLimited"] > 0:                                # 教学池箱子里有 5 份、限 1 次：两个数都要够
            left = min(left, box["_boxLimited"] - GP.drawn(s, box_id))
        if left < pulls:
            raise GachaError(NUMBER_ERROR, "箱子剩下的不够 %d 个" % pulls)
        for _ in range(pulls):
            key = G.draw_box(stock, done, rng)
            done[key] = done.get(key, 0) + 1
            rolled.append(key[1])
        taken = {"%d,%d" % k: n for k, n in done.items()}
    item, n = by_pull.get(box_id, {}).get(kind, (0, 0))
    extra[item] += n * (pulls if kind == A else 1)
    if len(rolled) > slots_left(s):
        raise GachaError(OVERFLOW, "角色栏放不下 %d 个" % len(rolled))

    updates, changes = [], []
    if not free:
        cur, item = _price_item(price_type)
        if cur:
            paid, updates = CUR.spend(s, [(cur, amount)])
            if not paid:
                raise RuntimeError("费用校验过了却扣不掉")
        else:
            taken_item, changes = B.take(s, item, amount, equipped)
            if not taken_item:
                raise RuntimeError("物品校验过了却扣不掉")
    uids, new_roles = [], []
    for rid in rolled:
        if grant(s, rid) == NEW:
            new_roles.append(rid)
            uids.append(base_uid(s, rid))
        else:
            uids += add_dupes(s, rid, 1)
    for item, n in extra.items():
        if n:
            changes += B.grant(s, B.Rules(design), item, n, False, None, equipped)
    draws = s.setdefault("gacha_draws", {})
    draws[str(box_id)] = int(draws.get(str(box_id)) or 0) + len(rolled)
    history = s.setdefault("gacha_role_draws", {}).setdefault(str(box_id), {})
    for rid in rolled:
        history[str(rid)] = int(history.get(str(rid)) or 0) + 1
    if taken is not None:
        s.setdefault("gacha_box_taken", {})[str(box_id)] = taken
        if season := schedule.gacha_season(box_id, day):
            s.setdefault("gacha_box_season", {})[str(box_id)] = season
    if daily:
        s.setdefault("gacha_daily", []).append(box_id)
    return {"rolled": rolled, "uids": uids, "new_roles": new_roles, "changes": changes, "updates": updates, "daily": daily}


def _box_left(design, s, box):
    stock = G.box_stock(_group_rows(design, s, box))
    taken = (s.get("gacha_box_taken") or {}).get(str(box["_id"])) or {}
    return sum(stock.values()) - sum(taken.values())


def last_one(design, s, box_id, now, day):
    """领 BOX 的最后一个奖励。返回 {"rolled": [角色], "uids": [...], "new_roles": [...]}。"""
    box = design.row("gacha_box", box_id)
    if not box or box["_boxType"] != GP.BOX or box_id not in GP.valid_ids(design, s, now, day):
        raise GachaError(NOT_IN_TIME, "池 %s 现在不开" % box_id)
    if not box["_lastOne"] or box_id in (s.get("gacha_last_one") or []):
        raise GachaError(WITHOUT_LAST_ONE, "池 %s 没有（或已领过）最后一个奖励" % box_id)
    if _box_left(design, s, box) > 0:
        raise GachaError(NOT_ALL, "池 %s 还没抽空" % box_id)
    if slots_left(s) < 1:
        raise GachaError(OVERFLOW, "角色栏满了")
    rid = box["_lastOne"]
    if grant(s, rid) == NEW:
        uids, new = [base_uid(s, rid)], [rid]
    else:
        uids, new = add_dupes(s, rid, 1), []
    s.setdefault("gacha_last_one", []).append(box_id)
    return {"rolled": [rid], "uids": uids, "new_roles": new}


def reset_box(design, s, box_id, now, day):
    """花 BC 重置 BOX 池。返回 {"updates": 货币更新}。"""
    box = design.row("gacha_box", box_id)
    if not box or box["_boxType"] != GP.BOX or box_id not in GP.valid_ids(design, s, now, day):
        raise GachaError(NOT_IN_TIME, "池 %s 现在不开" % box_id)
    if box["resetCost"] <= 0:
        raise GachaError(WRONG_METHOD, "池 %s 不能重置" % box_id)
    paid, updates = CUR.spend(s, [(BC, box["resetCost"])])
    if not paid:
        raise GachaError(WITHDRAW, "BC 不够")
    GP.forget(s, box_id)
    return {"updates": updates}
