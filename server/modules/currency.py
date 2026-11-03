"""货币（PlayerCurrency）：BC、米拉、七曜石（耀晶片）、友情点数。

存档键沿用旧实现：currencies {类型: [余额 amount_v, 有偿部分 amount_r]}（旧档里也可能是单个整数）。
新号全部从 0 开始（旧实现 2026-10-26 按用户要求定的，手游表里没有初始货币）。
同步发的种类和旧实现一样：BC、米拉、七曜石 7 种、友情，加上存档里出现过的。
其他货币留接口（2026-11-03 用户定）：公会点数（64）、竞技场点数（86）等，下面的函数本来就支持任意种类，
做到公会 / 竞技场商店时加进同步。充值相关的不实现：有偿 / 无偿 BC 分开记账（amount_r、BC_Real 2）、
DMM 版点数（10）、充值点数兑换抽卡货币都直接失效（amount_r 只原样保留、不再产生）；
原本要充值的商店道具做商店时改成点一下直接获得。

旧实现的商店、扭蛋、训练、副本等还在调 legacy/currency.py，桥把它们换成调这里（legacy_bridge.install_currency）。
下面的函数只操作装着 currencies 的字典 s，返回 (结果, [要推的 513 更新 JSON])。

上行 PlayerCurrencyServerCmd(uint cmd)；下行 Invoke(uint cmd, List<int>, List<string>)：512 同步、513 更新一种。
"""
import json

from ..ids import C_CURRENCY, S_CURRENCY

SYNC, SYNC_REPLY, UPDATE = 256, 512, 513
BC, MIRA, FRIENDSHIP = 1, 16, 48
INITIAL = (BC, MIRA, *range(32, 39), FRIENDSHIP)


def _raw(s, t):
    return s.setdefault("currencies", {}).get(str(t))


def get(s, t):
    v = _raw(s, t)
    if v is None:
        s["currencies"][str(t)] = v = 0
    return int(v[0]) if isinstance(v, list) else int(v)


def paid(s, t):
    """有偿部分（客户端 Currency.AmountCash 读 amount_r）。"""
    v = _raw(s, t)
    return int(v[1]) if isinstance(v, list) and len(v) > 1 else 0


def _json(s, t):
    return json.dumps({"type": t, "amount_r": paid(s, t), "amount_v": get(s, t)}, separators=(",", ":"))


def _set(s, t, value):
    s["currencies"][str(t)] = [value, paid(s, t)]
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


def can_pay(s, costs):
    """costs = [(类型, 数量), …]，同一类型可以出现多次。"""
    return all(get(s, t) >= a for t, a in _need(costs).items())


def spend(s, costs):
    """全部够才扣，返回 (是否扣成, 更新)。"""
    need = _need(costs)
    if not all(get(s, t) >= a for t, a in need.items()):
        return False, []
    updates = []
    for t in sorted(need):
        updates += _set(s, t, get(s, t) - need[t])
    return True, updates


def grant(s, t, amount):
    if amount <= 0:
        return get(s, t), []
    value = get(s, t) + amount
    return value, _set(s, t, value)


def set_value(s, t, value):
    """GM 直接设值。"""
    return value, _set(s, t, value)


def register(router):
    @router.route(S_CURRENCY, SYNC)
    def sync(ctx, rpc):
        s = {"currencies": ctx.state("currencies", {})}
        payload = sync_payload(s)
        ctx.put("currencies", s["currencies"])
        ctx.send(C_CURRENCY, u32=[[SYNC_REPLY]], s32=[[]], strs=[[payload]])
