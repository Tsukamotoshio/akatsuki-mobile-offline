"""货币（PlayerCurrency）服务器侧：Sync 应答 + 扣减 + Update 推送。

wire（PlayerCurrency / CurrencyRpcClientCmdRT 考证）：
    客户端 -> 服务器：Sync = 256
    服务器 -> 客户端：Sync = 512 / Update = 513 / Resync = 514 / Error = 65535
    Sync json：{"currencies": {type: {"type":T,"amount_r":R,"amount_v":V}}}
    Update json：单个 Currency（客户端按 type 替换后派发余额变化事件）
CurrencyType：1=BC(Cash) 2=Cash_Real 16=Mira 32..38=七曜石 48=Friendship

初值（2026-10-26 用户要求新档从零）：BC(1) / 友情(48) 都为 0；
Mira(16) / 七曜石·耀晶片(32-38) 归零（源端新号从零起步）。
⚠️ 登录奖励第 1 天（group 2 gift 100001）本身含 BC 150 + レインボーみっしぃ，
领奖后余额/角色会增加——那是奖励，不是初始值。
存档：conn.state["currencies"] = {str(type): [amount_v, amount_r]}
"""
import json

_INIT = {1: 0, 16: 0}
for _t in range(32, 39):
    _INIT[_t] = 0
_INIT[48] = 0


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _store(conn):
    return conn.state.setdefault("currencies", {})


def get(conn, ctype):
    st = _store(conn)
    v = st.get(str(ctype))
    if v is None:
        v = _INIT.get(int(ctype), 0)
        st[str(ctype)] = v
    if isinstance(v, list):
        return int(v[0])
    return int(v)


def _set(conn, ctype, value):
    st = _store(conn)
    old = st.get(str(ctype))
    r = int(old[1]) if isinstance(old, list) and len(old) > 1 else 0
    st[str(ctype)] = [int(value), r]


def paid(conn, ctype):
    """有偿余额（存档第二位）。客户端 Currency.AmountCash 读 amount_r。

    priceType=-4（有偿 BC）的持有量判定用；普通余额用 get()。
    """
    st = _store(conn)
    v = st.get(str(ctype))
    return int(v[1]) if isinstance(v, list) and len(v) > 1 else 0


def _currency_json(conn, ctype):
    st = _store(conn)
    v = st.get(str(ctype))
    r = int(v[1]) if isinstance(v, list) and len(v) > 1 else 0
    return json.dumps({"type": int(ctype), "amount_r": r,
                       "amount_v": get(conn, ctype)},
                      ensure_ascii=False, separators=(",", ":"))


STARTER_BC_GRANT = 1000000
STARTER_FRIEND_GRANT = 1000


def reclaim_starter_grant(conn):
    """回收 2026-10-10 模板误带的 100 万 BC / 1000 友情（一次性）。

    只在线服调用；不足 100 万/1000 的按 0 计（已花掉的部分不追成负数）。
    标记写入存档，避免每次登录重复扣。
    """
    if conn.state.get("starter_grant_reclaimed_v1"):
        return 0
    st = conn.state.setdefault("currencies", {})
    changed = 0
    for key, amount in (("1", STARTER_BC_GRANT),
                        ("48", STARTER_FRIEND_GRANT)):
        raw = st.get(key)
        if raw is None:
            continue
        if isinstance(raw, list):
            value = int(raw[0] or 0) if raw else 0
            amount_r = int(raw[1] or 0) if len(raw) > 1 else 0
        else:
            value = int(raw or 0)
            amount_r = 0
        new = max(0, value - amount)
        if new != value:
            st[key] = [new, amount_r]
            changed += 1
    conn.state["starter_grant_reclaimed_v1"] = True
    return changed


def payload(conn):
    """Sync 应答 json。"""
    c = {}
    types = set(_INIT.keys()) | {int(k) for k in _store(conn).keys()
                                 if str(k).isdigit()}
    for t in sorted(types):
        st = _store(conn)
        v = st.get(str(t))
        r = int(v[1]) if isinstance(v, list) and len(v) > 1 else 0
        c[str(t)] = {"type": t, "amount_r": r, "amount_v": get(conn, t)}
    return json.dumps({"currencies": c}, ensure_ascii=False,
                      separators=(",", ":"))


def can_pay(conn, costs):
    """costs = [(ctype, amount), ...]；全部够才 True。"""
    need = {}
    for t, a in costs:
        need[int(t)] = need.get(int(t), 0) + int(a)
    return all(get(conn, t) >= a for t, a in need.items())


def spend(conn, costs):
    """扣货币（先查够），推每类 Update(513)。返回 True=成功。"""
    need = {}
    for t, a in costs:
        need[int(t)] = need.get(int(t), 0) + int(a)
    if not all(get(conn, t) >= a for t, a in need.items()):
        return False
    for t, a in need.items():
        _set(conn, t, get(conn, t) - a)
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    import rpc_ids as R
    for t in sorted(need.keys()):
        conn.push(R.C_CURRENCY, uint32=[[513]], sint32=[[]],
                  strings=[[_currency_json(conn, t)]])
        _log("> [货币] %s -%s -> %s" % (t, need[t], get(conn, t)))
    return True


def grant(conn, ctype, amount):
    """加货币（奖励/耀晶片入账），推 Update(513) 并落盘。返回加后余额。"""
    ctype = int(ctype)
    amount = int(amount)
    if amount <= 0:
        return get(conn, ctype)
    _set(conn, ctype, get(conn, ctype) + amount)
    # 探索中的收入 → 记进本次副本战利品（通关报告"获得物"，items._acc_loot）
    try:
        import items as _IT
        _IT._acc_loot(conn, "currency", ctype, amount)
    except Exception:
        pass
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    # 日間「上級挑戦」9153「ミラは女神より尊い（20万ミラ獲得）」= 当日ミラ收入累计
    if ctype == 16:
        try:
            import achv as _A
            _A.on_daily(conn, "d_mira", amount)
        except Exception:
            pass
    import rpc_ids as R
    conn.push(R.C_CURRENCY, uint32=[[513]], sint32=[[]],
              strings=[[_currency_json(conn, ctype)]])
    return get(conn, ctype)


def set_value(conn, ctype, value):
    """GM 用：把某货币直接设成 value，推 Update(513) 并落盘。"""
    _set(conn, int(ctype), int(value))
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    import rpc_ids as R
    conn.push(R.C_CURRENCY, uint32=[[513]], sint32=[[]],
              strings=[[_currency_json(conn, int(ctype))]])
    _log("> [货币] %s = %s" % (int(ctype), get(conn, int(ctype))))
    return get(conn, int(ctype))
