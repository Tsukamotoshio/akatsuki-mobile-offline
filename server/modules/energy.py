"""体力（PlayerEnergy）：AP、竞技场、活动钥匙、无限之塔。

规则来自手游 energy 表（初始值、初始上限、能否超上限、回复周期）。和旧实现的差别：主 AP 初始 40（旧实现写死 100）。
表里另有 5001–5004（每日补满型），客户端 EnergyType 枚举里没有、也没有任何表引用，不处理。
自然回复：只有回复类型 0（按间隔）由客户端本地算（Energy.Refresh），服务器按同一模型记账：
  energy_cycle[类型] = 当前周期起点（epoch 秒）；低于上限时按 经过秒数 // 周期 兑现，余数就是 refresh_time_bias；
  到上限停表；满值被消耗时新周期从消耗时刻起算。
存档键沿用旧实现：energies {类型: 值}、energy_cycle。
主 AP 上限按分队等级算（player_lv，等级模块的键，这里只读）：表里只有初值 40，往上是服务器规则。
手游 wiki「分隊レベル経験値表」Lv1–72：每升一级 +3，升到 Lv2 和 5 的倍数级 +6（逐级核对一致）；
Lv73 以后（等级上限后来到 105）wiki 没有，按同一规律延伸（自定）。旧实现每级只 +1，存的 energy_cap 不再用。
升级时 AP 回满：客户端升级会弹「AP 全回復、MAX AP アップ！」。

旧实现的训练、副本、成就等还在调 legacy/energy.py 的函数，桥把它们换成调这里（legacy_bridge.install_energy），
规则只有这一份。下面的函数都只操作一个装着这三个键的字典 s，返回 (值, [要推的 513 更新 JSON])。

上行 PlayerEnergyServerCmd(uint cmd)；下行 Invoke(uint cmd, List<uint>, List<string>)：512 同步全部、513 更新一种。
"""
import json

from ..ids import C_ENERGY, S_ENERGY

SYNC, SYNC_REPLY, UPDATE = 256, 512, 513
TYPES = (1, 16, 17, 256, 4096)
ACTION = 1
KEYS = ("energies", "energy_cycle")


class Rules:
    def __init__(self, design):
        self._rows = design.table("energy")          # 整张表：成就等也可能发表里别的类型
        missing = [t for t in TYPES if t not in self._rows]
        if missing:
            raise ValueError("energy 表缺少类型 %s" % missing)

    def default(self, t):
        return self._rows[t]["_energyDefault"]

    def cap_default(self, t):
        return self._rows[t]["_energyCapDefault"]

    def ival(self, t):
        r = self._rows[t]
        return int(r["_energyAutoFillParam"]) if r["_energyAutoFillType"] == 0 else 0


def ap_cap(base, level):
    return base + sum(6 if lv == 2 or lv % 5 == 0 else 3 for lv in range(2, level + 1))


def cap(s, rules, t):
    if t != ACTION:
        return rules.cap_default(t)
    return ap_cap(rules.cap_default(t), int(s.get("player_lv") or 1))


def _regen(s, rules, t, now):
    iv, v = rules.ival(t), s["energies"][str(t)]
    if iv <= 0 or v >= cap(s, rules, t):
        return
    cycles = s.setdefault("energy_cycle", {})
    t0 = cycles.get(str(t))
    if t0 is None:
        cycles[str(t)] = now                         # 旧档 / 首次：从现在起算一个周期
        return
    gain = int((now - t0) // iv)
    if gain <= 0:
        return
    v = min(cap(s, rules, t), v + gain)
    s["energies"][str(t)] = v
    if v >= cap(s, rules, t):
        cycles.pop(str(t), None)
    else:
        cycles[str(t)] = t0 + gain * iv


def get(s, rules, t, now):
    energies = s.setdefault("energies", {})
    if str(t) not in energies:
        energies[str(t)] = cap(s, rules, t) if t == ACTION else rules.default(t)
    _regen(s, rules, t, now)
    return energies[str(t)]


def _json(s, rules, t, now):
    iv, t0 = rules.ival(t), (s.get("energy_cycle") or {}).get(str(t))
    v = s["energies"][str(t)]
    bias = int(now - t0) % iv if iv > 0 and t0 is not None and v < cap(s, rules, t) and now >= t0 else 0
    return json.dumps({"type": t, "energy": v, "energy_cap": cap(s, rules, t), "refresh_time_bias": bias},
                      separators=(",", ":"))


def sync_payload(s, rules, now):
    energies = {}
    for t in TYPES:
        get(s, rules, t, now)
        energies[str(t)] = json.loads(_json(s, rules, t, now))
    return json.dumps({"energies": energies}, separators=(",", ":"))


def _set(s, rules, t, value, now, restart_cycle):
    """设值并维护回复周期：到上限停表；低于上限且（满值被消耗 / 没有周期）就从现在起算。"""
    s["energies"][str(t)] = value
    if rules.ival(t) > 0:
        cycles = s.setdefault("energy_cycle", {})
        if value >= cap(s, rules, t):
            cycles.pop(str(t), None)
        elif restart_cycle or cycles.get(str(t)) is None:
            cycles[str(t)] = now
    return value, [_json(s, rules, t, now)]


def spend(s, rules, t, amount, now):
    cur = get(s, rules, t, now)
    if amount <= 0:
        return cur, []
    return _set(s, rules, t, max(0, cur - amount), now, restart_cycle=cur >= cap(s, rules, t))


def grant(s, rules, t, amount, now):
    """发放可以超过上限（表里 _energyCapExceedable 都是真）。"""
    cur = get(s, rules, t, now)
    if amount <= 0:
        return cur, []
    return _set(s, rules, t, cur + amount, now, restart_cycle=False)


def set_energy(s, rules, t, value, now):
    """GM 直接设值。"""
    get(s, rules, t, now)
    return _set(s, rules, t, max(0, value), now, restart_cycle=False)


def fill_all(s, rules, value, now):
    """GM 全部补满（value 为空时各自补到上限；已经超过上限的不往下压）。"""
    updates = []
    for t in TYPES:
        target = max(cap(s, rules, t), get(s, rules, t, now)) if value is None else value
        updates += set_energy(s, rules, t, target, now)[1]
    return value, updates


def level_up(s, rules, now):
    """分队升级（s["player_lv"] 已经是新等级）：AP 回满到新上限。"""
    new_cap = cap(s, rules, ACTION)
    s.setdefault("energies", {})[str(ACTION)] = new_cap
    s.setdefault("energy_cycle", {}).pop(str(ACTION), None)
    return new_cap, [_json(s, rules, ACTION, now)]


def register(router):
    @router.route(S_ENERGY, SYNC)
    def sync(ctx, rpc):
        s = {"energies": ctx.state("energies", {}), "energy_cycle": ctx.state("energy_cycle", {}),
             "player_lv": ctx.state("player_lv")}
        payload = sync_payload(s, Rules(ctx.design), ctx.clock.now().timestamp())
        for k in KEYS:
            ctx.put(k, s[k])
        ctx.send(C_ENERGY, u32=[[SYNC_REPLY], []], strs=[[payload]])
