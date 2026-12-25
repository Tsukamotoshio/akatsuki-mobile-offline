"""买 AP 和用 AP 药（PlayerShop 的 262 / 263）、快捷购买（261）。纯函数，改的是存档字典 s；校验全过才改（抛 Failed 时 s 没动）。

买 AP：花 BC 买一次 +100（trigger 999 的 _aEnergyVal）。价格读 progressive_price 表 `_price`：第 N 次买用第 N 行；行的价格是 -1（表尾）就沿用上一档
（客户端 SetApLast / GetApPrice 同义，反汇编核对过：行价 ≤ 0 时取最后一档的价格）。**每个业务日（JST 06:00）次数重置**（原版 wiki「一定時間経過で
50BC に戻る」；用户 2026-10-21 定按业务日），**每天最多买到 800BC 那一档（11 次）**（用户 2026-10-27 定）。存档键 buy_ap_day（业务日序号）、
buy_ap_times（下一次买的档位，从 1 起；旧存档格式不变）。AP 已经到上限不能买（客户端文本 76「APの貯蓄量が上限に達しました。APを購入できません」）；
没到上限时买完可以超过上限（wiki「上限を超える分も加算される」，体力表 _energyCapExceedable 都是真）。
用 AP 药：item 表 _class 11，加的量 = _param1 对应 trigger 的 _aEnergyVal × 个数；AP 已到上限不能用（文本 57「APが上限に達しました。
これ以上の回復はできません」）；同样可以超过上限（自定：原版没查到药的具体规则，按买 AP 一致）。
快捷购买（261）：客户端 QuickShopIds / QuickSelected 里选中的商店商品行，每行买一份，规则同购买（modules/shop 直接调 services/shop.buy）。
"""
from datetime import date

from . import bag as B
from . import currency as CUR
from . import energy as EN
from .role_training import Failed

EPOCH = date(1970, 1, 1)
MAX_TIMES = 11
AP_ITEM_CLASS = 11
BUY_AP_TRIGGER = 999
KEYS = ("buy_ap_day", "buy_ap_times")


class Full(Failed):
    """AP 已经到上限。"""


def day_number(business_day):
    """业务日（date）→ 存档里记的序号（和旧实现的 business_day 同一个数）。"""
    return (business_day - EPOCH).days


def times(s, today):
    """现在价格的档位（已买次数 + 1，1 起）。不是今天记的重置成 1；封顶 MAX_TIMES + 1（买满的标记）。"""
    if int(s.get("buy_ap_day") or 0) != today:
        return 1
    return min(max(int(s.get("buy_ap_times") or 1), 1), MAX_TIMES + 1)


def price(design, tier):
    """第 tier 档的 BC 价；表里该行价格不是正数就沿用前面最后一个正数价（SetApLast）。"""
    rows, cur = design.table("progressive_price"), 0
    for i in range(1, max(tier, 1) + 1):
        row = rows.get(i)
        if row is None:
            break
        if int(row["_price"]) > 0:
            cur = int(row["_price"])
    return cur


def _energy_value(design, trigger_id):
    row = design.row("trigger", trigger_id) or {}
    return int(row.get("_aEnergyVal") or 0) if row.get("_aEnergyEnabled") else 0


def buy_ap(design, s, rules, now, today):
    """买一次 AP。返回 {"times": 买完后的档位, "ap_updates": [体力 JSON], "updates": [货币更新]}。"""
    tier = times(s, today)
    if tier > MAX_TIMES:
        raise Failed("今天买满了")
    unit = price(design, tier)
    gain = _energy_value(design, BUY_AP_TRIGGER)
    if unit <= 0 or gain <= 0:
        raise Failed("没有价格或加量")
    if EN.get(s, rules, EN.ACTION, now) >= EN.cap(s, rules, EN.ACTION):
        raise Full("AP 已满")
    if not CUR.can_pay(s, [(CUR.BC, unit)]):
        raise Failed("BC 不够")
    paid, updates = CUR.spend(s, [(CUR.BC, unit)])
    if not paid:
        raise RuntimeError("费用校验过了却扣不掉")
    _, ap_updates = EN.grant(s, rules, EN.ACTION, gain, now)
    s["buy_ap_day"], s["buy_ap_times"] = today, tier + 1
    return {"times": tier + 1, "ap_updates": ap_updates, "updates": updates}


def use_potion(design, s, rules, item_id, amount, now):
    """用 AP 药。返回 {"changes": 背包变化, "ap_updates": [体力 JSON]}。"""
    row = design.row("item", item_id)
    gain = _energy_value(design, int(row["_param1"])) * amount if row and row["_class"] == AP_ITEM_CLASS else 0
    if amount < 1 or gain <= 0:
        raise Failed("不是 AP 药")
    equipped = B.equipped_slots(s.get("orbments"))
    if B.count(s, item_id, equipped) < amount:
        raise Failed("药不够")
    if EN.get(s, rules, EN.ACTION, now) >= EN.cap(s, rules, EN.ACTION):
        raise Full("AP 已满")
    taken, changes = B.take(s, item_id, amount, equipped)
    if not taken:
        raise RuntimeError("物品校验过了却扣不掉")
    _, ap_updates = EN.grant(s, rules, EN.ACTION, gain, now)
    return {"changes": changes, "ap_updates": ap_updates}

