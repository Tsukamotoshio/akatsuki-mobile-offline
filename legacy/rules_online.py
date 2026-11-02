# -*- coding: utf-8 -*-
"""在线版规则（本任务默认修改目标）。

用户口径（2026-10-30）：本任务只改开发版/在线版；离线版修改另开任务。
所有在线-only 的新规则尽量放这里，离线版 rules_offline.py 保持不动。
"""
# 2026-10-30 用户指定追加奖励（结算列表一起显示；2026-10-31 改为首通制）：
# 无限之塔每层 500BC（仅首次通关）；战斗训练（序章-终章）每关 300BC
# （仅首次通关）；大乱斗每关 300BC + 钻石/黑/红猫推荐状各 3/12/25 张
# （两者都只在**每关每日首次通关**给）。
# BC 结算面板没有原生货币格（UISepithMenu 只绑七曜耀晶片），所以往
# Reward.items 里塞一个「BC xN」礼盒道具做展示（class 8，item 215=500 /
# 220=300），**这个展示道具不发放**；BC 本体直接进货币账。
BONUS_TOWER_BC = 500
BONUS_TRAINING_BC = 300
BONUS_ROYALE_BC = 300
BONUS_ROYALE_ITEMS = {1276: 3, 1124: 12, 1125: 25}   # ダイヤ/クロガネ/グレン
BC_DISPLAY_ITEM = {500: 215, 300: 220}

# 2026-10-31 用户口径：BC 不再每场都给——
#   * 无限之塔：每层只有**首次通关**给 500BC；
#   * 战斗训练（序章-终章）：每关只有**首次通关**给 300BC；
#   * 大乱斗：**每关每日首次通关**给 300BC（推荐状仍每场都给）。
# 账本随存档持久化（quests.SAVE_KEYS）：
#   bonus_tower_first    [塔层 id]
#   bonus_training_first [训练关 te]
#   bonus_royale_day     {"day": JST06 周期号, "te": [当天已领的关]}
# 旧进度补记：首次计算时把 quest 已完成的塔层/训练关写进账本，
# 重打不再算首通（只对更新后新通关的层/关发 BC）。
BONUS_TOWER_FIRST_KEY = "bonus_tower_first"
BONUS_TRAINING_FIRST_KEY = "bonus_training_first"
BONUS_ROYALE_DAY_KEY = "bonus_royale_day"
BONUS_BACKFILL_KEY = "bonus_first_backfill_v1"

# 体力/钥匙：线上 10 把 / 3h，塔 30
CAP_OF = {16: 8, 17: 3, 256: 10, 4096: 30}
FILL_IVAL = {1: 360, 16: 3600, 17: 3600, 256: 10800, 4096: 900}


def potential_cap():
    """训练潜在力单项上限（紫猫 21 / 粉猫 31 的随机属性）：+99。"""
    return 99


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:                       # noqa: BLE001
        pass


def _day_index():
    """JST 06:00 换日周期号（与大乱斗每日首次一致）。"""
    import login_bonus as _LB
    return int(_LB._cycle_index())


def _id_set(conn, key):
    v = conn.state.get(key)
    if not isinstance(v, list):
        v = []
    return set(int(x) for x in v if str(x).lstrip("-").isdigit())


def _set_ids(conn, key, values):
    conn.state[key] = sorted(int(x) for x in values)


def _ensure_bonus_backfill(conn):
    """旧进度补记：已完成的塔层/训练关视为「已领过首通」。

    只跑一次（`bonus_first_backfill_v1`）。quest 已完成说明这层/关在
    旧版（每场都给 BC）已经通过，更新后重打不应再算首通。
    """
    if conn.state.get(BONUS_BACKFILL_KEY):
        return
    import quests as Q
    tower_done = set()
    try:
        import endless_tower as ET
        for tid_s, row in (ET._floors() or {}).items():
            try:
                tid = int(tid_s)
            except (TypeError, ValueError):
                continue
            qid = int((row or {}).get("quest") or 0)
            if qid and Q.done(conn, qid):
                tower_done.add(tid)
    except Exception as e:                  # noqa: BLE001
        _log("! [奖励] 首通账本补记（塔）失败：%s %s"
             % (type(e).__name__, e))
    training_done = set()
    try:
        import training as T
        for te_s, row in (T._load() or {}).items():
            try:
                te = int(te_s)
            except (TypeError, ValueError):
                continue
            if int((row or {}).get("_book") or 0) != 0:
                continue
            qid = int((row or {}).get("_quest") or 0) or (te + 40000)
            if qid and Q.done(conn, qid):
                training_done.add(te)
    except Exception as e:                  # noqa: BLE001
        _log("! [奖励] 首通账本补记（训练）失败：%s %s"
             % (type(e).__name__, e))
    old_tower = _id_set(conn, BONUS_TOWER_FIRST_KEY)
    old_training = _id_set(conn, BONUS_TRAINING_FIRST_KEY)
    _set_ids(conn, BONUS_TOWER_FIRST_KEY, old_tower | tower_done)
    _set_ids(conn, BONUS_TRAINING_FIRST_KEY, old_training | training_done)
    conn.state[BONUS_BACKFILL_KEY] = True
    if tower_done or training_done:
        _log("> [奖励] 首通账本补记：塔 %d 层 / 训练 %d 关"
             "（旧进度重打不再发首通 BC）"
             % (len(tower_done), len(training_done)))


# ---------------------------------------------------------------------------
# 在线版原皮战技增强（A+B 组，目标威力 1200）
# ---------------------------------------------------------------------------
# 数据由 `servers/build_craft_power_online.py` 从
# `exports/craft_balance_A_B_1200.json` 生成：
#   A 组 20 人（最高威力 <200，倍率 6.06–12.00×）
#   B 组 104 人（200–399，倍率 3.09–6.00×）
# 排除 53 个回复/辅助战技后共 245 个伤害战技。2026-10-31 用户口径：
# 在线版**所有战斗**（剧情/副本/训练/竞技场/讨伐/世界BOSS）由
# battle._skill_power() 使用；离线版保持原值。
_CRAFT_POWER = None


def craft_power_override():
    """skill_id(int) -> 增强后威力(int)。文件缺失时返回空表。"""
    global _CRAFT_POWER
    if _CRAFT_POWER is None:
        import io
        import json
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "craft_power_online.json")
        try:
            with io.open(path, encoding="utf-8") as f:
                d = json.load(f)
            raw = d.get("skill_new_power") or {}
            _CRAFT_POWER = {int(k): int(v) for k, v in raw.items()}
        except (OSError, ValueError):
            _CRAFT_POWER = {}
    return _CRAFT_POWER


def extra_battle_bonus(conn):
    """本场胜利的追加奖励 -> (items, currency, display_items)。

    * items：真实发放的物品（大乱斗推荐状）；
    * currency：真实发放的货币（BC）；
    * display_items：只进结算列表、不发放（BC 展示道具）。
    """
    items = {}
    currency = {}
    display = {}

    def _bc(amount):
        if amount <= 0:
            return
        currency[1] = currency.get(1, 0) + int(amount)
        di = BC_DISPLAY_ITEM.get(int(amount))
        if di:
            display[di] = display.get(di, 0) + 1

    _ensure_bonus_backfill(conn)
    mobs = conn.state.get("battle_mobs") or {}
    tid = int(mobs.get("trigger_id") or 0)
    # 必须确认**本场**就是塔/训练战：塔战败或训练撤退时 tower_battle /
    # quickbattle 不会被清（after_battle 只在胜利时调用），若不比对
    # trigger_id，下一场普通战斗会白送 500/300BC。
    tw = int(conn.state.get("tower_battle") or 0)
    if tw and tid == 200000 + tw:
        got = _id_set(conn, BONUS_TOWER_FIRST_KEY)
        if tw not in got:                    # 每层只有首次通关给
            _bc(BONUS_TOWER_BC)
            _set_ids(conn, BONUS_TOWER_FIRST_KEY, got | {tw})
            _log("> [奖励] 无限之塔第 %s 层首通 +%sBC"
                 % (tw, BONUS_TOWER_BC))
    qb = conn.state.get("quickbattle")
    if qb and int(qb.get("trigger") or 0) == tid and tid:
        te = int(qb.get("te") or 0)
        try:
            import training as _T
            row = _T.stage(te) or {}
            # book0（序章-终章）的行没有 _book 字段；缺省 0，行不存在才 -1。
            book = int(row.get("_book") or 0) if row else -1
        except Exception:
            book = -1
        if book == 2:                        # 大乱斗
            # 每关每日首次通关才给 BC + 推荐状（2026-10-31 用户）。
            day = _day_index()
            st = conn.state.get(BONUS_ROYALE_DAY_KEY)
            if (not isinstance(st, dict)
                    or int(st.get("day") or -1) != day):
                st = {"day": day, "te": []}
                conn.state[BONUS_ROYALE_DAY_KEY] = st
            lst = st.get("te")
            if not isinstance(lst, list):
                lst = []
                st["te"] = lst
            got = set(int(x) for x in lst
                      if str(x).lstrip("-").isdigit())
            if te and te not in got:
                for iid, n in BONUS_ROYALE_ITEMS.items():
                    items[iid] = items.get(iid, 0) + int(n)
                _bc(BONUS_ROYALE_BC)
                lst.append(te)
                _log("> [奖励] 大乱斗 %s 当日首通 +%sBC + 推荐状"
                     % (te, BONUS_ROYALE_BC))
        elif book == 0:                      # 战斗训练（序章-终章）
            got = _id_set(conn, BONUS_TRAINING_FIRST_KEY)
            if te and te not in got:         # 每关只有首次通关给
                _bc(BONUS_TRAINING_BC)
                _set_ids(conn, BONUS_TRAINING_FIRST_KEY, got | {te})
                _log("> [奖励] 战斗训练 %s 首通 +%sBC"
                     % (te, BONUS_TRAINING_BC))
    return items, currency, display
