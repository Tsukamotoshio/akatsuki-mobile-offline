"""扭蛋的抽（PlayerGacha 1 → 2）：校验、算价、扣费、抽、发角色、记账。校验全过才改存档（抛 GachaError 时 s 没动）。
概率在 services/gacha（概率池 draw、BOX 池 draw_box）；清单和同步数据在 services/gacha_pools。

请求 u32 = [池, 抽法 A 单抽 / B 十连, 次数, 保底券类型, 自动补购, 引き直し]。
抽法行（gacha_method）：_priceType 付什么（-1 BC、-2 抽卡券（物品 121）、-4 有偿 BC（离线不区分，同扣 BC）、正数 = 物品 id）、
_priceA / _numberA 单抽的价格和每次抽几个、_priceB / _numberB 十连的、_limitedGroupB 十连有限定格。
  - 池有第二个抽法（_gachaMethod2，如 30374 的 186 号券）：付得起就用它，付不起退回第一个（客户端 UpdateLotteryButton 同样选；旧实现实机核对过）。
  - 单抽按次数收（价格 × 次数 / _numberA，次数 1 – 50）；十连固定 _numberB 个、收 _priceB。_numberA 是 0 的池（30347）没有单抽。
  - 十连限定格：抽法行 _limitedGroupB = 1 且池里有 _limitedSectionCheck 的行时，十连的最后一格只在带标记的行里抽（稀有度按比例列在这些行有的稀有度里分），
    就是 wiki 说的「10 連で ★4 以上 1 体確定」（带标记的行都是 ★4 以上）；没有带标记的行的池（BOX 池 30032 – 30034）每抽独立。（推断，依据见 services/gacha）
  - 教学池（1）不收费（自定：新档没有教学券 106 也要能完成教学，用户 2026-10-30 定）。
  - 每抽一个角色实例（services/role_instances：新角色本体，已有的加複製体，没有转碎片的机制），发完角色栏放不下整个十连就整个不抽（RolesIsOverflow）。
  - BOX 池：箱子里每格有固定份数，一次拿 1 份不放回，抽完这箱（剩余不够这一次）回 GachaNumberError；存档 gacha_box_taken {池: {"档位,角色": 份数}}。
  还没做的（4e-3）：保底券（spTicket）、自动补购、引き直し、每日特价、十连送的引换券、BOX 的最后一个奖励和重置。
存档键：gacha_draws {池: 已抽次数}、gacha_role_draws {池: {角色: 次数}}（旧实现同名同格式）、gacha_box_taken。
"""
import random

from . import bag as B
from . import currency as CUR
from . import gacha as G
from . import gacha_pools as GP
from .role_data import base_uid
from .role_instances import NEW, add_dupes, grant, slots_left

A, B_TEN = 1, 2
MAX_SINGLES = 50
TUTORIAL_BOX = 1
BC, TICKET_ITEM = CUR.BC, 121
# 客户端 GachaErrno
NOT_IN_TIME, WRONG_METHOD, NOT_ENOUGH, OVERFLOW, NUMBER_ERROR = 1, 2, 3, 7, 11


class GachaError(Exception):
    def __init__(self, errno, why):
        super().__init__(why)
        self.errno = errno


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
    """价格类型 → (货币, 物品)：-1 / -4 是 BC，-2 是抽卡券，正数是物品。"""
    if price_type in (-1, -4):
        return BC, None
    return None, TICKET_ITEM if price_type == -2 else price_type


def _affordable(s, price_type, amount, equipped):
    cur, item = _price_item(price_type)
    return CUR.get(s, cur) >= amount if cur else B.count(s, item, equipped) >= amount


def draw(design, s, box_id, kind, number, now, day, rng=random):
    """抽。返回 {"rolled": [角色], "uids": [实例], "new_roles": [本体新发的], "changes": 背包变化, "updates": 货币更新, "cost": ...}。"""
    if kind not in (A, B_TEN) or (kind == A and not 1 <= number <= MAX_SINGLES):
        raise GachaError(WRONG_METHOD, "抽法 %s 次数 %s 不对" % (kind, number))
    box = design.row("gacha_box", box_id)
    if not box or box_id not in GP.valid_ids(design, s, now, day):
        raise GachaError(NOT_IN_TIME, "池 %s 现在不开" % box_id)
    equipped = B.equipped_slots(s.get("orbments"))
    free = box_id == TUTORIAL_BOX
    if free:
        method = design.row("gacha_method", box["_gachaMethod"])
        pulls = number if kind == A else method["_numberB"]
        price_type = amount = 0
    else:
        method, price_type, amount = _method(design, s, box, kind, number, equipped)
        pulls = number if kind == A else method["_numberB"]
        if not _affordable(s, price_type, amount, equipped):
            raise GachaError(NOT_ENOUGH, "付不起")
    rows = _group_rows(design, s, box)
    rolled, taken = [], None
    if box["_boxType"] == GP.PROBABILITY:
        slots = G.pool(rows)
        limited = G.pool(rows, limited_only=True) if kind == B_TEN and method["_limitedGroupB"] else {}
        try:
            for i in range(pulls):
                rolled.append(G.draw(box, limited if limited and i == pulls - 1 else slots, rng)[1])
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
    draws = s.setdefault("gacha_draws", {})
    draws[str(box_id)] = int(draws.get(str(box_id)) or 0) + len(rolled)
    history = s.setdefault("gacha_role_draws", {}).setdefault(str(box_id), {})
    for rid in rolled:
        history[str(rid)] = int(history.get(str(rid)) or 0) + 1
    if taken is not None:
        s.setdefault("gacha_box_taken", {})[str(box_id)] = taken
    return {"rolled": rolled, "uids": uids, "new_roles": new_roles, "changes": changes, "updates": updates}
