"""体力/AP（PlayerEnergy）服务器侧：Sync 应答 / 消耗推送。

规则（战斗训练用 EnergyType.Action=1 的 AP，见 PanelQuickBattle.BattleButtonOnClickAction）：
    客户端点「出战」先自查 GetEnergy(Action) >= 关卡 _ap，不够就弹提示不发出战；
    够 → 发 Execute(2)。**扣体力是服务器的活**（本模块）——
    原样只查不扣会让 AP 永远 100/100（用户报"每场战斗理应消耗AP但是没有消耗"）。

wire（PlayerEnergy + PlayerEnergyClientCmdRT 反编译考证）：
    客户端 -> 服务器：Sync = 256
    服务器 -> 客户端：cmd 512 Sync / 513 Update / 65535 Error
        RT 读桶：u32[0]=[cmd]、strings[0]=[json]（与 Sync 同形）
    Sync json：{"energies": {type: {"type":T,"energy":E,"energy_cap":C,
                                    "refresh_time_bias":B}, ...}}
    Update json：单个 Energy（客户端按 type 替换后 Dispatch —— HUD 实时刷新）

EnergyType：Action=1（主 AP）, Arena=16, Arena_Re=17, EventAP=256, EndlessTower=4096

⚠️ 2026-10-13 晚⑦（用户报"イベント探索地的钥匙上限好像没有这么多"）：
**各类型的上限不同，不能共用 AP 的 energy_cap**（此前 EventAP 显示 100/114）。
文本 998=「イベントの鍵」——EventAP 就是探索地解锁用的"鍵"（UIEventAP 组件
显示 "{cur} / {cap}"）。原版实机资料 [itumo 博客 2016-11-20]："鍵は時間で
1ずつ、**最大で3まで回復**し、実績などで貰える場合は上限を超えて加算"。
**2026-10-30 用户改版（仅线上）：上限 3→10，回复 6h→3h**
（见下方 CAP_OF/FILL_IVAL；离线保持原版 3 把 / 6h）。
CAP_OF 其余值来自客户端 EnergyDefine 硬编码 capMax（Arena 8 / Arena_Re 3 /
EndlessTower 原 10、线上改 30；都是 energyCapExceedable=true，超上限仅限发放）。
Action 上限 = get_cap（随分隊升级 +1/级 的 energy_cap）。
回复周期（客户端本地倒计时，EnergyDefine.energyAutofillIval）：
    Action 360s / Arena 3600s / Arena_Re 3600s /
    EventAP **线上 10800s(3h) / 离线 21600s(6h)** / EndlessTower 900s。

⚠️ 2026-10-14 晚⑫（用户："我明明有1把钥匙，但是开不了锁，提示钥匙不够"）：
**服务器必须实现自然回复**——客户端 Energy.Refresh（反编译 325648）是真的会
按 `value<cap 时 num2 += elapsed//ival` **本地加值**、`refresh_time_bias`=周期
内已过秒数（我们此前恒发 0 = "新周期从此刻开始"）。前一版注解"服务器不用管
（客户端自己走表）"是**错的**：用户昨晚 00:49 用掉最后 1 把键，客户端今晨
06:49 本地回复出 1 把（面板显示 鍵 1/3、回復まで 4:09）、而服务器账上仍是 0
→ cmd21 解锁校验 0<1 被拒。现按同一模型记账：
  - conn.state["energy_cycle"] = {str(type): 周期起点 epoch 秒}（SAVE_KEYS）；
  - 低于上限时按 elapsed//ival 兑现回复、余数即 refresh_time_bias；
  - 到上限停表；满值被消耗 → 新周期从消耗时刻起算（与客户端收 513 后
    重建 Energy 对象的锚点一致）。

存档：conn.state["energies"] = {str(type): energy}（在 quests.SAVE_KEYS 里）
"""
import json
import time

import server_config as SC

_TYPES = (1, 16, 17, 256, 4096)
CAP = 100
# 分隊升级会推高 Action(AP) 上限（实机对照：分隊レベルアップ时客户端弹
# panel_rewardnotifier 的 _rewardnotifier5「AP 全回復、MAX AP アップ！」，
# 所以服务器必须真的回满 + 抬上限，否则 HUD 数值不动 = 用户报的 bug）。
# 上限存 conn.state["energy_cap"]（缺省 CAP）。
ACTION = 1
EVENTAP = 256
# 固定上限类型（Action 除外；来源见文件头注释）。
# 2026-10-30 用户口径：本任务只改开发版/在线版；离线版规则固定。
# 数值表放 rules_online / rules_offline，离线版不在本任务里改。
if SC.ONLINE_RULES:
    import rules_online as _RULES
else:
    import rules_offline as _RULES

CAP_OF = dict(_RULES.CAP_OF)
# 自然回复周期（秒；客户端 EnergyDefine._ENERGY_SETTING.energyAutofillIval 原值）
FILL_IVAL = dict(_RULES.FILL_IVAL)


def business_day(now=None):
    """JST 06:00 换日的业务日序号（每日重置类功能共用）。

    epoch 秒 + 9h（JST）− 6h（06:00 换日）= +3h，再整除 86400。
    与 challenge.py 的每日周期、日替任务复位保持同一边界。
    """
    t = time.time() if now is None else float(now)
    return int((t + 3 * 3600) // 86400)



def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _store(conn):
    return conn.state.setdefault("energies", {})


def _cycles(conn):
    """类型 -> 回复周期起点（epoch 秒）。见文件头"自然回复"注释。"""
    return conn.state.setdefault("energy_cycle", {})


def _ival(etype):
    return int(FILL_IVAL.get(int(etype), 0))


def _cap_for_regen(conn, etype):
    """回复用的上限——**不经过 cap_of**（cap_of→get_cap→get(ACTION) 会与
    _materialize 递归）。Action 直读 energy_cap。"""
    if int(etype) == ACTION:
        c = conn.state.get("energy_cap")
        return CAP if c is None else int(c)
    return int(CAP_OF.get(int(etype), CAP))


def _materialize(conn, etype):
    """把"自周期起点以来自然回复的体力"兑现进账（客户端 Energy.Refresh 同模型）。

    低于上限且有周期起点时：gain = elapsed//ival → 加值；仍有余额则周期起
    点前推整周期数（余数留给 bias）；到上限（含超帽发放）停表。返回是否变化。
    """
    etype = int(etype)
    iv = _ival(etype)
    if iv <= 0:
        return False
    st = _store(conn)
    v = st.get(str(etype))
    if v is None:
        return False
    v = int(v)
    cap = _cap_for_regen(conn, etype)
    if v >= cap:
        return False
    cyc = _cycles(conn)
    t0 = cyc.get(str(etype))
    now = time.time()
    if t0 is None:
        cyc[str(etype)] = now          # 旧档/首访：从当下起算一个新周期
        return False
    gain = int((now - float(t0)) // iv)
    if gain <= 0:
        return False
    v = min(cap, v + gain)
    st[str(etype)] = v
    if v >= cap:
        cyc.pop(str(etype), None)      # 到顶停表
    else:
        cyc[str(etype)] = float(t0) + gain * iv
    _log("> [体力] %s 自然回复 +%s -> %s" % (etype, gain, v))
    return True


def _bias(conn, etype):
    """当前周期已过的秒数（= 报文 refresh_time_bias；到顶/无周期给 0）。"""
    etype = int(etype)
    iv = _ival(etype)
    if iv <= 0:
        return 0
    st = _store(conn)
    v = st.get(str(etype))
    if v is None or int(v) >= _cap_for_regen(conn, etype):
        return 0
    t0 = _cycles(conn).get(str(etype))
    if t0 is None:
        return 0
    el = time.time() - float(t0)
    if el < 0:
        return 0
    return int(el) % iv                # materialize 后必 <iv；取模防时钟回拨


def cap_of(conn, etype):
    """某类型当前上限：Action=energy_cap（升级涨），其余=固定设计值。"""
    if int(etype) == ACTION:
        return get_cap(conn)
    return int(CAP_OF.get(int(etype), CAP))


def get(conn, etype):
    st = _store(conn)
    v = st.get(str(etype))
    if v is None:
        if int(etype) == ACTION:
            # ⚠️ 不能走 cap_of（cap_of→get_cap→get(ACTION) 首访时无限递归）；
            # 直接读 energy_cap。
            v = conn.state.get("energy_cap")
            v = CAP if v is None else int(v)
        else:
            v = cap_of(conn, etype)   # 首访默认满（原先一律 100——EventAP 超帽）
        st[str(etype)] = v
    _materialize(conn, etype)         # 自然回复（晚⑫）
    return int(st.get(str(etype)))


def get_cap(conn):
    """AP(Action) 上限（分隊升级会提升；默认 CAP）。

    自愈：上限没存盘但当前 AP 已超过 CAP（旧档/半写状态）时按当前值兜底，
    避免出现 "101/100" 这种显示错。"""
    cap = conn.state.get("energy_cap")
    if cap is None:
        return max(CAP, get(conn, ACTION))
    return int(cap)


def _normalize(conn):
    """固定上限类型的旧档自愈：超过上限的既有值压回上限。

    （旧档里 EventAP/Arena 等被初值 100 撑爆——100 从来不是发放所得。）
    返回是否有改动。"""
    st = _store(conn)
    changed = False
    for t, c in CAP_OF.items():
        v = st.get(str(t))
        if v is None:
            continue
        if int(v) > int(c):
            st[str(t)] = int(c)
            changed = True
    if changed:
        try:
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
    return changed


def _energy_json(conn, etype, value, cap=None):
    # refresh_time_bias：客户端 Energy.Refresh 把它当成"当前周期已过秒数"——
    # 恒 0 会让客户端每收一次更新就把回复倒计时重置（晚⑫ 修）。
    return json.dumps({"type": int(etype), "energy": int(value),
                       "energy_cap": int(cap if cap is not None else CAP),
                       "refresh_time_bias": int(_bias(conn, etype))},
                      ensure_ascii=False, separators=(",", ":"))


def raise_cap_and_fill(conn, delta):
    """分隊升级：AP 上限 +delta，当前值全回复，推 513 Update 实时刷 HUD。

    （实机对照：升级弹「AP 全回復、MAX AP アップ！」——客户端通知是自动的，
    数值是本模块的活。）返回新上限。
    """
    delta = max(0, int(delta or 0))
    cap = get_cap(conn) + delta
    conn.state["energy_cap"] = cap
    _store(conn)[str(ACTION)] = cap
    _cycles(conn).pop(str(ACTION), None)      # 满值 → 停表
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    import rpc_ids as R
    conn.push(R.C_ENERGY, uint32=[[513], []],
              strings=[[_energy_json(conn, ACTION, cap, cap)]])
    _log("> [体力] 分隊升级：AP 全回复 + 上限 +%d -> %d" % (delta, cap))
    return cap


def sync_payload(conn):
    """Sync(256) 的应答 json（各类型当前值；h_energy 用）。"""
    _normalize(conn)                      # 旧档超帽值压回（EventAP 100→3）
    e = {}
    for t in _TYPES:
        e[str(t)] = json.loads(
            _energy_json(conn, t, get(conn, t), cap_of(conn, t)))
    return json.dumps({"energies": e}, ensure_ascii=False, separators=(",", ":"))


def spend(conn, etype, amount):
    """扣体力并推 Update(513)，HUD 实时刷新。返回扣后值。

    amount<=0 时只返回当前值（训练的教学关 _ap=0，不推）。"""
    amount = int(amount or 0)
    cur = get(conn, etype)                # get 里已 materialize 回复
    if amount <= 0:
        return cur
    cap = cap_of(conn, etype)
    was_full = cur >= cap
    cur = max(0, cur - amount)
    _store(conn)[str(etype)] = cur
    if _ival(etype) > 0 and cur < cap:
        cyc = _cycles(conn)
        if was_full or cyc.get(str(etype)) is None:
            # 满值被消耗（或旧档无周期）→ 新周期从此刻起算——
            # 与客户端收到本 513 重建 Energy 对象的锚点一致（晚⑫）。
            cyc[str(etype)] = time.time()
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    import rpc_ids as R
    conn.push(R.C_ENERGY, uint32=[[513], []],
              strings=[[_energy_json(conn, etype, cur, cap)]])
    _log("> [体力] 消耗 %s=%s 点：%s -> %s" % (etype, amount, cur + amount, cur))
    return cur


def grant(conn, etype, amount):
    """加体力（可超上限——原版：実績/购买等发放不受能量帽限制，
    EnergyDefine.energyCapExceedable=true）。推 513。返回加后值。"""
    amount = int(amount or 0)
    cur = get(conn, etype)
    if amount <= 0:
        return cur
    cap = cap_of(conn, etype)
    cur = cur + amount
    _store(conn)[str(etype)] = cur
    if _ival(etype) > 0:
        cyc = _cycles(conn)
        if cur >= cap:
            cyc.pop(str(etype), None)     # 到/超上限：停表
        elif cyc.get(str(etype)) is None:
            cyc[str(etype)] = time.time()
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    import rpc_ids as R
    conn.push(R.C_ENERGY, uint32=[[513], []],
              strings=[[_energy_json(conn, etype, cur, cap)]])
    _log("> [体力] %s +%s -> %s（可超上限）" % (etype, amount, cur))
    return cur


def set_energy(conn, etype, value):
    """GM：把某类体力直接设为 value，推 513 让 HUD 实时刷新，并落盘。

    走 gm_now.txt 的 `ap [N]`（见 game_server.command_watcher）。
    """
    value = max(0, int(value))
    _store(conn)[str(etype)] = value
    if _ival(etype) > 0:
        cyc = _cycles(conn)
        if value >= cap_of(conn, etype):
            cyc.pop(str(etype), None)
        elif cyc.get(str(etype)) is None:
            cyc[str(etype)] = time.time()
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    import rpc_ids as R
    conn.push(R.C_ENERGY, uint32=[[513], []],
              strings=[[_energy_json(conn, etype, value, cap_of(conn, etype))]])
    return value


def fill_all(conn, value=None):
    """GM：全类型体力一起补满（ap 指令无参时；每类补到自己的上限）。

    给了 value 则按统一数值（旧行为，GM 显式指定时照办）。"""
    for t in _TYPES:
        set_energy(conn, t, cap_of(conn, t) if value is None else value)
    _log("> [体力] GM 补满：全部 %d 类 -> %s"
         % (len(_TYPES), "各自上限" if value is None else value))
    return value
