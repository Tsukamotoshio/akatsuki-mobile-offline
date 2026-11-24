"""货币（PlayerCurrency）：BC、米拉、七曜石（耀晶片）、友情点数。

存档键沿用旧实现：currencies {类型: [余额 amount_v, 有偿部分 amount_r]}（旧档里也可能是单个整数）。
新号全部从 0 开始（旧实现 2026-10-26 按用户要求定的，手游表里没有初始货币）。
同步发的种类和旧实现一样：BC、米拉、七曜石 7 种、友情，加上存档里出现过的。
其他货币留接口（2026-11-03 用户定）：公会点数（64）、竞技场点数（86）等，下面的函数本来就支持任意种类，做到公会 / 竞技场商店时加进同步。

BC 分有偿和无偿（2026-11-24 用户定，恢复；规则来自游戏内文本）：amount_v 是全部 BC，amount_r 是其中有偿的部分，无偿 = amount_v − amount_r。
  - 花 BC 先花无偿，不够再花有偿（文本 200010705「アイテム購入時は無償BCから消費されます」）：花完之后有偿部分不超过余额。
  - 通过游戏玩出来的、充值时附送的（おまけ）都算无偿；只有充值的本金是有偿。
  - 标「有偿 BC」的价格（商城 _currency_type 2、抽法 _priceType −4）只花有偿部分；有偿不够就买不了（文本 200010710 的提示「有償ブレイサーコイン：{0}」）。
    成本里用 BC_REAL（2）表示，它不是一种单独存的货币，读它得到的是 BC 的有偿部分。
  - BC 的持有上限是 99999999，有偿无偿合计（文本 200010205）。
DMM 版点数（10）、充值点数兑换抽卡货币不实现。

货币账是多个模块共用的（背包卖却得米拉、扩容扣 BC，商店、扭蛋……），所以放在服务层；同步请求的处理在 modules/currency.py。
旧实现的商店、扭蛋、训练、副本等还在调 legacy/currency.py，桥把它们换成调这里（legacy_bridge.install_currency）。
下面的函数只操作装着 currencies 的字典 s，返回 (结果, [要推的 513 更新 JSON])；推送用 update_rpc。

上行 PlayerCurrencyServerCmd(uint cmd)；下行 Invoke(uint cmd, List<int>, List<string>)：512 同步、513 更新一种。
"""
import json

from ..ids import C_CURRENCY

SYNC, SYNC_REPLY, UPDATE = 256, 512, 513
BC, BC_REAL, MIRA, FRIENDSHIP = 1, 2, 16, 48
BC_CAP = 99999999
INITIAL = (BC, MIRA, *range(32, 39), FRIENDSHIP)


def _raw(s, t):
    return s.setdefault("currencies", {}).get(str(t))


def get(s, t):
    if t == BC_REAL:
        return paid(s, BC)
    v = _raw(s, t)
    if v is None:
        s["currencies"][str(t)] = v = 0
    return int(v[0]) if isinstance(v, list) else int(v)


def paid(s, t):
    """有偿部分（客户端 Currency.AmountCash 读 amount_r）。"""
    v = _raw(s, t)
    return min(int(v[1]), get(s, t)) if isinstance(v, list) and len(v) > 1 else 0            # 有偿不会超过总额


def _json(s, t):
    return json.dumps({"type": t, "amount_r": paid(s, t), "amount_v": get(s, t)}, separators=(",", ":"))


def _set(s, t, value, paid_part=None):
    keep = paid(s, t) if paid_part is None else paid_part
    s["currencies"][str(t)] = [value, min(keep, value)]               # 花掉的先是无偿部分：有偿不会超过余额
    return [_json(s, t)]


def sync_payload(s):
    types = set(INITIAL) | {int(k) for k in s.setdefault("currencies", {}) if str(k).isdigit()}
    return json.dumps({"currencies": {str(t): {"type": t, "amount_r": paid(s, t), "amount_v": get(s, t)}
                                      for t in sorted(types)}}, separators=(",", ":"))


def _need(costs):
    need = {}
    for t, a in costs:
        need[t] = need.get(t, 0) + a
    return need


def _affordable(s, need):
    real, bc = need.get(BC_REAL, 0), need.get(BC, 0)
    if real and paid(s, BC) < real:
        return False
    if (real or bc) and get(s, BC) < real + bc:
        return False
    return all(get(s, t) >= a for t, a in need.items() if t not in (BC, BC_REAL))


def can_pay(s, costs):
    """costs = [(类型, 数量), …]，同一类型可以出现多次；类型 BC_REAL（2）只花有偿部分。"""
    return _affordable(s, _need(costs))


def spend(s, costs):
    """全部够才扣，返回 (是否扣成, 更新)。BC 先花无偿，再花有偿；BC_REAL 的部分从有偿里扣。"""
    need = _need(costs)
    if not _affordable(s, need):
        return False, []
    real, bc = need.pop(BC_REAL, 0), need.pop(BC, 0)
    updates = []
    if real or bc:
        updates += _set(s, BC, get(s, BC) - real - bc, paid(s, BC) - real)      # _set 把有偿部分夹到余额里：先花掉的是无偿的
    for t in sorted(need):
        updates += _set(s, t, get(s, t) - need[t])
    return True, updates


def grant(s, t, amount):
    """得到货币（游戏里玩出来的、附送的：BC 算无偿）。BC 到上限为止。"""
    if t == BC_REAL:
        return charge(s, amount)                                    # 得到有偿 BC = 充值本金
    if amount <= 0:
        return get(s, t), []
    value = get(s, t) + amount
    if t == BC:
        value = min(value, BC_CAP)
    return value, _set(s, t, value)


def charge(s, paid_amount, bonus=0):
    """充值：本金是有偿 BC，附送（おまけ）是无偿。到上限为止（有偿优先保留）。"""
    value = min(get(s, BC) + paid_amount + bonus, BC_CAP)
    return value, _set(s, BC, value, min(paid(s, BC) + paid_amount, value))


def set_value(s, t, value):
    """GM 直接设值。BC_REAL 不是单独存的货币，不能直接设。"""
    if t == BC_REAL:
        raise ValueError("有偿 BC 是 BC 的一部分，不能单独设值")
    return value, _set(s, t, value)


def update_rpc(update):
    """513 更新的 RPC 参数（index, u32, s32, strs），给别的模块在同一个 Ctx 里推货币变化。"""
    return C_CURRENCY, [[UPDATE]], [[]], [[update]]
