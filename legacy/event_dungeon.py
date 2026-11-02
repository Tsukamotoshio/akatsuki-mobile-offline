# -*- coding: utf-8 -*-
"""イベント探索（特殊イベント）列表应答（2026-10-13 晚）。

用户报："イベント标签里的イベント探索，点开没副本"——mock 对 cmd 17/19
只回 "{}"，面板列表为空。数据源 = servers/event_dungeons.json
（_build_event_dungeon.py 从 design_2 的 event_dungeon 表导出，119 行 =
原版全部特殊イベント副本）。

客户端 SetEventList（反编译 L326531）逐 key 读：
    "1" startTime(long) / "2" restTime(long) / "3" [unlockStatus…]
    / "4" waterLevel / "9" [passLimit…] / "10" outTime(0/1)
    （"5" members 仅 Type==2 读；客户端叠加补丁把 10/11 改成 type=2
      = 好友共斗私设活动，所以公开列表也必须给 "5":"{}"。）
解锁状态语义（L216923+）：0=未开放（显示「アンロック」），>0=开放中的剩余
秒数，-1=已开放・无倒计时（"---"），-2=关闭。
离线单机：全部列出；**按设计表 _unlock_cost 逐难度定初始态**（cost>0 →
锁定、用鍵开 30 分钟；cost=0 → 常开 -1）；passLimit 用设计表原值；
startTime 现时刻、剩余 7 天（面板显示用）。
"""
import json
import os
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROWS = None

# ---- 曜日限定「セピスの日」（③⁷⁷g，2026-10-16）----
# event 26-32 / instance 124-130 =「○セピスの日ドロップUP」（subtype=1，banner
# 5043-5062 = 741x241_XXa 大图系列，PNG 已导出）。曜日表（用户 wiki 表实锤）：
#   月=地 火=火 水=水 木=風 金=時 土=空 日=幻
# 当日该元素的**日版本**替换常時条目（event 1-7；wiki："月曜日以外"= 常時
# 当天不出）。datetime.weekday()：Mon=0。
DAY_BY_WEEKDAY = {0: (26, 1), 1: (28, 3), 2: (27, 2), 3: (29, 4),
                  4: (30, 5), 5: (31, 6), 6: (32, 7)}
# 日版本 instance（领双倍判定用；dungeon._on_salvage 读此集合）
DAY_INSTANCES = frozenset(range(124, 131))
# 日版本 instance → 常時 instance（section 链相同：只换 banner/双倍，
# 不改副本内容）——sections_of 用它兜底。
DAY_INSTANCE_ALIAS = {124: 101, 125: 102, 126: 103, 127: 104, 128: 105,
                      129: 106, 130: 107}


def _load():
    global _ROWS
    if _ROWS is None:
        try:
            with open(os.path.join(_HERE, "event_dungeons.json"),
                      encoding="utf-8") as f:
                _ROWS = json.load(f)
        except (OSError, ValueError):
            _ROWS = {}
    return _ROWS


# 2026-10-21：活动探索地轮换（战斗工具写 event_list_override.json）。
# {"use": true, "ids": [10, 1, 2, ...]} —— 顺序 = 面板顺序（startTime 递减），
# 第一条 subtype=1 的活动放顶部大横幅。按 mtime 热载入，下次开面板生效。
_EVENT_OV = None
_EVENT_OV_MTIME = None


def _load_override():
    global _EVENT_OV, _EVENT_OV_MTIME
    p = os.path.join(_HERE, "event_list_override.json")
    try:
        st = os.stat(p)
    except OSError:
        return {}
    if _EVENT_OV_MTIME == st.st_mtime_ns:
        return _EVENT_OV or {}
    try:
        with open(p, encoding="utf-8") as f:
            _EVENT_OV = json.load(f) or {}
    except (OSError, ValueError):
        _EVENT_OV = {}
    _EVENT_OV_MTIME = st.st_mtime_ns
    return _EVENT_OV


def public_list_json(conn=None, use_override=True):
    """cmd 17 的列表 JSON：{ "<id>": {...}, ... }。

    2026-10-13 晚（用户口径）：全量 119 个特殊イベント太糊脸——**只保留
    1 个特殊 + 全部日常**：
      * 日常（常設/曜日探索）= id 1..9：七曜セピス探索地×7 +
        ミラの宝物庫 + みっしぃ☆パラダイス（desc 文本里标着「常設探索地」）。
      * ③⁷⁷g：当日元素的「○セピスの日」（id 26-32）替换对应常時条目
        （周一地/周二火/周三水/周四風/周五時/周六空/周日幻）。
      * 特殊 = id 10**計略の森**——subtype=1（Main），客户端 UpdateInfo 把
        **第一条 subtype==1** 放面板顶部大横幅（其余进下方小横幅翻页格）。
        ⚠️ 晚②改：原定 id 15 リーシャ挑戦状——其 section 2910-2912 在
        webroot 里**没有楼层文件**（进入必加载失败），换成楼层齐全的計略の森
        （8001-8013，floor_generating 权威链 80001-80013）。
    客户端解析（SetEventList L326531）只读 "1"/"2"/"3"/"4"/"9"/"10"；
    排序 SortByStartTime 为 StartTime 降序（比较器写了两次 `>`，等值时
    保持原顺序）——给递增的 startTime（special 最大）保证列表顺序稳定。
    """
    now = int(time.time())
    rows = _load()
    # 2026-10-21：战斗工具「活动探索地轮换」优先。override.use + ids 非空时
    # **完全按 ids 顺序**下发（不再做曜日替换）；否则走原来的默认表。
    keep = ()
    ov = _load_override() if use_override else {}
    if ov.get("use") and ov.get("ids"):
        seen = set()
        for raw in ov.get("ids") or []:
            try:
                rid = str(int(raw))
            except (TypeError, ValueError):
                continue
            if rid in seen or rid not in rows:
                continue
            seen.add(rid)
            keep += (rid,)
    if not keep:
        # ③⁷⁷g：按星期替换当日元素——常時 event 1-7 里被"日"选中的那个换成
        # event 26-32（例：周五 = 時セピスの日 → event 5 换成 30）。位置不变
        # （startTime 按序递减），banner/名称随行数据自动变，8/9/10 不受影响。
        import server_time as _ST
        _day_ev, _repl = DAY_BY_WEEKDAY[_ST.weekday()]
        keep = ("10",) + tuple(str(_day_ev if i == _repl else i)
                               for i in range(1, 10))
    out = {}
    for i, rid in enumerate(keep):
        r = rows.get(rid)
        if not r:
            continue
        lim = list(r.get("pass_limit") or [])
        # ⚠️ 数组长度必须 >= 该 instance 实际下发的 section 数：
        # 客户端 UIDungeonDetail.BuildInfo 对每个 section i 调
        # EventDungeon.CheckSectionClose(i) → UnlockStatus[i]（List<long>），
        # 越界直接 ArgumentOutOfRangeException 把面板打崩（2026-10-13 实机：
        # 計略の森 13 个 section vs unlockStatus 只有 8 格，20:03:47 实锤）。
        secs = sections_of(r.get("instance"))
        n = max(4, len(lim), len(secs))
        if len(lim) < n:
            lim = lim + [lim[-1] if lim else -1] * (n - len(lim))
        # ---- unlockStatus（2026-10-13 晚⑤⑥；2026-10-14 按原版收紧）----
        # 语义（反编译 EventDungeon）：值是**剩余秒数**（Refresh 每秒递减，
        # ≤0 → 回锁 / OutTime 时 -2）；0=未开放（面板显示「アンロック」+鍵）；
        # **-1=已开放・无倒计时**（客户端显示 "---"；= 原版"常時"入口）。
        # 规则（2026-10-14 用户："改成原版都要钥匙"——设计表逐难度
        # _unlock_cost/_unlock_time 实锤）：
        #   * cost>0（**含第一个难度**！）：初始锁定（0）→ 用鍵开
        #     （handlers cmd21 → 扣 cost 把「イベントの鍵」、开 unlock_time
        #     分钟；日课组 セピス探索地/ミラ/みっしぃ 每节都是 1 把・30 分钟；
        #     挑戦状系首节 0 把、上級 2 把、究極 3 把）。
        #   * cost==0（計略の森/単発イベント/挑戦状首节…）：常开 = -1。
        # ⚠️ 旧的"首节一律送 7 天开放"是开发期豁免（免试玩卡钥匙），已撤。
        # ⚠️ 用 1 当"已开放"是错的：1 秒后就归 0 又变回锁（"解锁第三个却是
        # 第一个"观感根源之一）。
        # ⚠️ 2026-10-13 晚⑥（用户："开了锁的退出去以后重进页面又锁上了"）：
        # 解锁状态必须**服务器持久化**——面板每次重开会重新拉列表（cmd17，
        # 点横幅/倒计时都会触发），不存的话解锁态被初值覆盖回锁。
        # conn.state["evt_unlock"] = {event_id: {section_idx: expire_epoch}}，
        # 列表里换算成剩余秒数下发（SAVE_KEYS，跨重启也留）。
        cost = list(r.get("unlock_cost") or [])
        rest_secs = 7 * 86400
        unlocks = (_unlocks(conn).get(rid) or {}) if conn is not None else {}
        ust = []
        for k in range(n):
            c = int(cost[k]) if k < len(cost) else 0
            if c == 0:
                ust.append(-1)          # 免费・无期限（常開）
                continue
            exp = int(unlocks.get(str(k)) or 0)
            ust.append(max(0, exp - now) if exp > now else 0)
        out[rid] = {
            "1": now - i,                # startTime（special 最大 → 排最前）
            "2": rest_secs,              # restTime（剩余时间显示）
            "3": ust,                    # unlockStatus（剩余秒数；0=未开）
            "4": 0,                      # waterLevel
            # 客户端 SetEventList 只在设计 _type==2 时解析 "5"；公开列表
            # 里的 10/11 现在是 type=2（私人活动用），必须给空成员表，
            # 否则 Value["5"].ToString() 空引用把公开列表整页打断。
            "5": "{}",
            "9": lim,                    # passLimit
            "10": 0,                     # outTime
        }
    return json.dumps(out, ensure_ascii=False)


def row_of(event_key):
    """按客户端 eventKey 取设计行（EventDungeon 构造：split('_') 取 [1] 当 id；
    单段时整体是 id）。找不到回 {}。"""
    try:
        parts = str(event_key or "").split("_")
        rid = str(int(parts[1] if len(parts) > 1 else parts[0]))
    except (ValueError, IndexError):
        return {}
    return (_load().get(rid) or {})


_PP = None
_LAST_EVT_PRICE = 500


def _pp():
    """progressive_price.json（全量表，_dev_dump_progressive.py 导）。

    ⚠️ 该表还给 handlers._ap_price（BC 买 AP）供数——**同一个文件**，
    别用别的脚本覆盖成精简版（2026-10-13 晚⑦ 踩过一次）。"""
    global _PP
    if _PP is None:
        try:
            with open(os.path.join(_HERE, "progressive_price.json"),
                      encoding="utf-8") as f:
                _PP = json.load(f)
        except (OSError, ValueError):
            _PP = {}
    return _PP


def evt_ap_price(conn):
    """当前购买 1 把「イベントの鍵」的 BC 价。

    复刻客户端 DesignProgressivePriceForm.GetEvtApPrice(buyEvtApTimes)：
    有行且 _evtApPrice>0 → 用它；否则回退 _lastEvtPriceData=500
    （SetEvtApLast：扫到 _evtApPrice==-1 的行(id5)时取**上一行** id4 的价）。
    价梯：100/200/350/500，之后恒 500。
    """
    try:
        t = int((conn.state.get("buy_evt_ap_times") or 0)) if conn is not None else 0
    except (TypeError, ValueError):
        t = 0
    r = _pp().get(str(t)) or {}
    p = int(r.get("_evtApPrice") or 0)
    return p if p > 0 else _LAST_EVT_PRICE


def event_id_of(event_key):
    """eventKey -> 事件 id（int；解析失败 0）。EventDungeon 构造同款解析。"""
    try:
        parts = str(event_key or "").split("_")
        return int(parts[1] if len(parts) > 1 else parts[0])
    except (ValueError, IndexError):
        return 0


def _unlocks(conn):
    """conn.state["evt_unlock"]：{str(event_id): {str(section_idx0): expire_epoch}}。

    2026-10-13 晚⑥：解锁（cmd21）必须落账——面板每次重开都会重新拉列表
    （点横幅/倒计时都触发 SendPublicEventListReq），不持久化的话刚开锁的
    难度会被初值覆盖回去（用户："退出去重进又锁上 / 不退一会也自己锁"）。"""
    return conn.state.setdefault("evt_unlock", {})


def record_unlock(conn, event_id, idx0, seconds):
    """记一条解锁截止时间（epoch 秒）。idx0 = 面板里的 0 基下标。"""
    if not event_id or conn is None:
        return
    per = _unlocks(conn).setdefault(str(int(event_id)), {})
    per[str(int(idx0))] = int(time.time()) + int(seconds)


_SECTIONS = None


def _event_sections():
    """event_sections.json {instance: [section...]}（_build_event_sections.py 产）。

    只含**有楼层数据**的 section——事件副本面板（GetList cmd 6）按它下发，
    避免面板给出一个进不去的难度。"""
    global _SECTIONS
    if _SECTIONS is None:
        try:
            with open(os.path.join(_HERE, "event_sections.json"), encoding="utf-8") as f:
                _SECTIONS = json.load(f)
        except (OSError, ValueError):
            _SECTIONS = {}
    return _SECTIONS


def sections_of(instance):
    """该事件副本 instance 的真实 section 列表（没登记返回 []）。

    ③⁷⁷g：日版本 instance（124-130）没在 event_sections.json 里单独登记——
    按 DAY_INSTANCE_ALIAS 落到同元素的常時 instance（链相同）。"""
    i = int(instance or 0)
    secs = _event_sections().get(str(i)) or []
    if not secs and i in DAY_INSTANCE_ALIAS:
        secs = _event_sections().get(str(DAY_INSTANCE_ALIAS[i])) or []
    return [int(s) for s in secs]


def is_event_instance(instance):
    """instance 是否属于イベント探索（活动/特殊副本）。

    只认 event_sections.json 里登记过（有楼层可打）的 instance；日版本
    124-130 通过 DAY_INSTANCE_ALIAS 归到常時 instance。普通探索地
    （section 5001-5342 等）不在这里。"""
    i = int(instance or 0)
    if i <= 0:
        return False
    if str(i) in _event_sections():
        return True
    return i in DAY_INSTANCE_ALIAS


_LIMITED_INSTANCES = None


def limited_instances():
    """期间限定活动（event_dungeon.subtype=1）的 instance 集合。

    event_dungeons.json 同一个 instance 可能有 subtype 0（常设列表行）和
    subtype 1（期间限定活动主 banner）两行；只要有一行 subtype=1 就算
    活动。宝物庫/みっしぃ等常设特殊副本不在这个集合里。
    """
    global _LIMITED_INSTANCES
    if _LIMITED_INSTANCES is None:
        s = set()
        for row in (_load() or {}).values():
            try:
                if int(row.get("subtype") or 0) == 1 and row.get("instance"):
                    s.add(int(row["instance"]))
            except (TypeError, ValueError):
                continue
        _LIMITED_INSTANCES = s
    return _LIMITED_INSTANCES


def is_limited_event_instance(instance):
    """instance 是否是期间限定活动副本（subtype=1）。"""
    try:
        return int(instance or 0) in limited_instances()
    except (TypeError, ValueError):
        return False


def is_limited_event_section(instance, section):
    """期间限定活动副本且 section 属于它的楼层链。"""
    try:
        return (is_limited_event_instance(instance)
                and int(section or 0) in sections_of(instance))
    except (TypeError, ValueError):
        return False


# ---- 七曜セピス探索地（2026-10-26 用户第 4 条 / 2026-10-27 第 6 条）----
# 只有「セピス的七个副本」需要固定战斗背景；其他活动副本
# （宝物庫/みっしぃ/計略の森/期间限定…）保持原背景。
#   常時：instance 101-107（地/水/火/風/時/空/幻）
#   日版本：instance 124-130（○セピスの日，见 DAY_INSTANCE_ALIAS）
#
# 2026-10-27 用户第 6 条：**不再按当天曜日变化**，改成元素固定对应
# （battle_scene 表行 id，不是 bNN 数字：18=b08 / 19=b09 / 20=b10 /
#  21=b11 / 22=b12 / 23=b13 / 24=b14）：
#   風=b11(21) / 地=b08(18) / 水=b09(19) / 火=b10(20) /
#   時=b12(22) / 空=b13(23) / 幻=b14(24)
SEPITH_BATTLE_SCENES = {
    101: 18, 124: 18,      # 地 → b08
    102: 19, 125: 19,      # 水 → b09
    103: 20, 126: 20,      # 火 → b10
    104: 21, 127: 21,      # 風 → b11
    105: 22, 128: 22,      # 時 → b12
    106: 23, 129: 23,      # 空 → b13
    107: 24, 130: 24,      # 幻 → b14
}
SEPITH_INSTANCES = frozenset(range(101, 108)) | DAY_INSTANCES


def sepith_battle_scene(instance):
    """七曜セピス探索地 → 固定战斗背景（battle_scene 行 id）；非セピス None。"""
    try:
        return SEPITH_BATTLE_SCENES.get(int(instance or 0))
    except (TypeError, ValueError):
        return None


def is_sepith_instance(instance):
    """instance 是否属于七曜セピス探索地（常時 101-107 + 日版本 124-130）。"""
    try:
        return int(instance or 0) in SEPITH_INSTANCES
    except (TypeError, ValueError):
        return False


def is_sepith_section(instance, section):
    """七曜セピス探索地且 section 属于它的楼层链。"""
    try:
        return (is_sepith_instance(instance)
                and int(section or 0) in sections_of(instance))
    except (TypeError, ValueError):
        return False


def is_event_section(instance, section):
    """instance 是活动/特殊副本且 section 属于它的楼层链。"""
    try:
        return (is_event_instance(instance)
                and int(section or 0) in sections_of(instance))
    except (TypeError, ValueError):
        return False
