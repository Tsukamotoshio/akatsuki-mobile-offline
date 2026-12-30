"""货币（PlayerCurrency）：BC、米拉、七曜石（耀晶片）、友情点数。

存档键沿用旧实现：currencies {类型: [余额 amount_v, 有偿部分 amount_r]}（旧档里也可能是单个整数）。
新号全部从 0 开始（旧实现 2026-10-26 按用户要求定的，手游表里没有初始货币）。
同步发的种类和旧实现一样：BC、米拉、七曜石 7 种、友情，加上存档里出现过的。
其他货币留接口（2026-11-03 用户定）：公会点数（64）、竞技场点数（86）等，下面的函数本来就支持任意种类，做到公会 / 竞技场商店时加进同步。

BC 分有偿和无偿（2026-11-24 用户定，恢复；规则来自游戏内文本和客户端 Currency 类）：存档里 currencies[类型] = [无偿数量 amount_v, 有偿数量 amount_r]，
两个数相加才是持有的总数（客户端 Currency.Balance = AmountCash + AmountFree，实机看到的就是和）；旧档只有无偿（有偿是 0 或没有）。
  - 花 BC 先花无偿，不够再花有偿（文本 200010705「アイテム購入時は無償BCから消費されます」）。
  - 通过游戏玩出来的、充值时附送的（おまけ）都算无偿；只有充值的本金是有偿。
  - 标「有偿 BC」的价格（商城 _currency_type 2、抽法 _priceType −4）只花有偿部分；有偿不够就买不了（文本 200010710 的提示「有償ブレイサーコイン：{0}」）。
    成本里用 BC_REAL（2）表示，它不是一种单独存的货币，读它得到的是有偿数量。
  - BC 的持有上限是 99999999，有偿无偿合计（文本 200010205）。
DMM 版点数（10）、充值点数兑换抽卡货币不实现。

货币账是多个模块共用的（背包卖却得米拉、扩容扣 BC，商店、扭蛋……），所以放在服务层；同步请求的处理在 modules/currency.py。
下面的函数只操作装着 currencies 的字典 s，返回 (结果, [要推的 513 更新 JSON])；推送用 update_rpc。

上行 PlayerCurrencyServerCmd(uint cmd)；下行 Invoke(uint cmd, List<int>, List<string>)：512 同步、513 更新一种。
"""
import json

from ..ids import C_CURRENCY

SYNC, SYNC_REPLY, UPDATE, INCENTIVE_RECORD_REPLY = 256, 512, 513, 516
BC, BC_REAL, MIRA, FRIENDSHIP = 1, 2, 16, 48
BC_CAP = 99999999
GAINED = "gained"                       # currencies 里的一个键（不是种类，同步不发）：累计得到多少米拉，成就用
INITIAL = (BC, MIRA, *range(32, 39), FRIENDSHIP)


def _raw(s, t):
    return s.setdefault("currencies", {}).get(str(t))


def _pair(s, t):
    """(无偿, 有偿)。没有这个种类给 (0, 0)，不建条目。"""
    v = _raw(s, t)
    if isinstance(v, list):
        return int(v[0]), (int(v[1]) if len(v) > 1 else 0)
    return (int(v), 0) if v is not None else (0, 0)


def get(s, t):
    """持有的总数（无偿 + 有偿）；BC_REAL 给有偿数量。读一个没有的种类会建一个 0 的条目（新号的货币从 0 开始）。"""
    if t == BC_REAL:
        return paid(s, BC)
    if _raw(s, t) is None:
        s["currencies"][str(t)] = 0
    return sum(_pair(s, t))


def paid(s, t):
    """有偿数量（客户端 Currency.AmountCash 读 amount_r）。"""
    return _pair(s, t)[1]


def _json(s, t):
    free, real = _pair(s, t)
    return json.dumps({"type": t, "amount_r": real, "amount_v": free}, separators=(",", ":"))


def _put(s, t, free, real):
    s["currencies"][str(t)] = [free, real]
    return [_json(s, t)]


def sync_payload(s):
    types = set(INITIAL) | {int(k) for k in s.setdefault("currencies", {}) if str(k).isdigit()}
    pairs = {t: _pair(s, t) for t in sorted(types)}
    return json.dumps({"currencies": {str(t): {"type": t, "amount_r": real, "amount_v": free} for t, (free, real) in pairs.items()}}, separators=(",", ":"))


def _need(costs):
    need = {}
    for t, a in costs:
        need[t] = need.get(t, 0) + a
    return need


def _affordable(s, need):
    real, bc = need.get(BC_REAL, 0), need.get(BC, 0)
    if real and paid(s, BC) < real:
        return False
    if (real or bc) and sum(_pair(s, BC)) < real + bc:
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
        free, have = _pair(s, BC)
        have -= real
        from_free = min(free, bc)
        updates += _put(s, BC, free - from_free, have - (bc - from_free))
    for t in sorted(need):
        updates += _put(s, t, get(s, t) - need[t], 0)
    return True, updates


def _room(s, t, amount):
    """BC 加得上多少（持有上限 BC_CAP，有偿无偿合计）。"""
    return min(amount, max(0, BC_CAP - sum(_pair(s, t)))) if t == BC else amount


def grant(s, t, amount):
    """得到货币（游戏里玩出来的、附送的：BC 算无偿）。BC 到上限为止。"""
    if amount <= 0:
        return get(s, t), []
    if t == BC_REAL:
        return charge(s, amount)                                    # 得到有偿 BC = 充值本金
    free, real = _pair(s, t)
    add = _room(s, t, amount)
    if t == MIRA:
        s["currencies"][GAINED] = int(s["currencies"].get(GAINED) or 0) + add
    return free + real + add, _put(s, t, free + add, real)


def charge(s, paid_amount, bonus=0):
    """充值：本金是有偿 BC，附送（おまけ）是无偿。到上限为止（有偿优先保留）。"""
    free, real = _pair(s, BC)
    real_add = _room(s, BC, max(0, paid_amount))
    free_add = min(max(0, bonus), max(0, BC_CAP - free - real - real_add))
    return free + real + real_add + free_add, _put(s, BC, free + free_add, real + real_add)


def set_value(s, t, value):
    """GM 直接设总数。BC_REAL 不是单独存的货币，不能直接设。设低了先压无偿，再压有偿。"""
    if t == BC_REAL:
        raise ValueError("有偿 BC 是 BC 的一部分，不能单独设值")
    value = max(0, value)
    real = min(paid(s, t), value)
    return value, _put(s, t, value - real, real)


def incentive_record(s):
    """516 充值奖励的领取记录：只有首充（奖励表的 id 1）。记录里有它，客户端登录后就不再弹首充的横幅。"""
    got = s.get("first_charge")
    return C_CURRENCY, {"u32": [[INCENTIVE_RECORD_REPLY]], "s32": [[1 if got else 0]], "strs": [['{"1":1}'] if got else []]}


def update_rpc(update):
    """513 更新的 RPC 参数（index, u32, s32, strs），给别的模块在同一个 Ctx 里推货币变化。"""
    return C_CURRENCY, [[UPDATE]], [[]], [[update]]
