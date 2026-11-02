"""快速战斗「战斗训练」（QuickBattle · training_event）服务器侧。

客户端流程（PanelQuickBattle 实机考证）：
    打开面板 -> PlayerTrainingEvent.SendSyncReq -> S_TRAINING_EVENT cmd=1
        【必须回 C_TRAINING_EVENT cmd=17，否则面板一直转圈（用户报的问题）】
        回包：u32=[[17],[errno=0]] u64=[[id]] strings=[['{"entrance":{},
              "purchase":{}}']]（id 原样回显，客户端据此匹配 AsyncOp）
    选关点「出战」-> cmd=2 Execute [trainingEventID, browsableTriggerID]
        -> 回 cmd=18 [0, trainingEventID]（客户端把入场次数 +1）
        -> 同时服务器推该关的战斗（training_event._trigger，如 70010 =
           _aBattleEnable: mob_group 5010 / scene 205），复用剧情战斗管线
    选关「自動訓練」-> cmd=4 Rush [trainingEventID, browsableTriggerID]
        -> 回 cmd=20 [0, trainingEventID, exp] + strargs[0]=GiftBoxResultInfo；
           要求該关 ★3 已达成 + item 98「自動訓練チケット」×1 + AP；
           直接结算（礼盒/食材/奖励编辑/分隊经验），**不开战斗**。
    战斗胜利（battle.push_end_battle 的**胜利刹那**）-> 服务器立刻补推该关任务的
        check 触发器（quest._stepTriggersOnCheck[0]，如 41012 → 30059 =
        _aQuestAtype=1 完成 + _triggerOnReward 礼物盒）+ 授予 _stageAchv 星级；
        客户端打完自己切回街区、面板自动重开，Sync 时
        CheckQuestIsCompletedAndShowReward 看到任务 Completed 就弹报酬。
        ★ 训练战斗**不要**推 Exploration SwitchCity 回城（见 battle._training_battle）：
          客户端 OnBattleStart 会记 BattleBackScene=district，打完自己切回来，
          服务器再推一次只会让街区重载（"加载两次"）并把面板顶掉。

数据：training_events.json（build_training_events.py 从 design 导出）。
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_TABLE = None


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _load():
    global _TABLE
    if _TABLE is None:
        try:
            with open(os.path.join(_HERE, "training_events.json"), encoding="utf-8") as f:
                _TABLE = json.load(f)
        except (OSError, ValueError):
            _TABLE = {}
    return _TABLE


def stage(tid):
    return _load().get(str(tid))


_FOOD_DROPS = None


def _load_food_drops():
    """training_food_drops.json：训练关说明【食材ドロップ】→ item id 列表。"""
    global _FOOD_DROPS
    if _FOOD_DROPS is None:
        p = os.path.join(_HERE, "training_food_drops.json")
        try:
            with open(p, encoding="utf-8") as f:
                _FOOD_DROPS = json.load(f)
        except (OSError, ValueError):
            _FOOD_DROPS = {}
    return _FOOD_DROPS


_RECOLLECTION_SCENES = None
_RECOLLECTION_MTIME = None


def _recollection_scene(te):
    """回想战斗（book1 且 chapter>0）的战斗背景覆盖（2026-10-27 用户第 2 条）。

    recollection_scenes.json: {trainingEventId: battle_scene row id}，
    按 mtime 热加载；没有配置返回 0（沿用触发器里的 _aBattleScene）。
    """
    global _RECOLLECTION_SCENES, _RECOLLECTION_MTIME
    p = os.path.join(_HERE, "recollection_scenes.json")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        mt = None
    if _RECOLLECTION_SCENES is None or _RECOLLECTION_MTIME != mt:
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            _RECOLLECTION_SCENES = {
                int(k): int(v) for k, v in d.items()
                if str(k).lstrip("-").isdigit() and int(v) > 0}
        except (OSError, ValueError, TypeError):
            _RECOLLECTION_SCENES = {}
        _RECOLLECTION_MTIME = mt
    return int(_RECOLLECTION_SCENES.get(int(te or 0)) or 0)


ROYALE_EXTRA_DROP_RATE = 0.30

# 大乱闘 BOSS 的角色推荐状 **item id**（按章）：
#   1/4 サラ → 1203（text 51203）、2/5 シャロン → 1195（text 51195）、
#   3/6 トヴァル → 1227（text 51227）。
# ⚠️ 旧实现从 _rewardType 里找 1116/1117/1118——那三个是
#   「ブロンズみっしぃ★1/2/3の推薦状」，不是角色推荐状；而且每章
#   _rewardType 都是 1116（みっしぃ），所以 30% 额外掉落一直在发错东西。
_ROYALE_LETTER_BY_CHAPTER = {
    1: 1203, 2: 1195, 3: 1227,
    4: 1203, 5: 1195, 6: 1227,
}


def _royale_letter_iid(row):
    """大乱闘章节的角色推荐状 item id（1203/1195/1227）。"""
    ch = int(row.get("_chapter") or 0)
    return int(_ROYALE_LETTER_BY_CHAPTER.get(ch) or 0)


def _reward_kind(row):
    """奖励编辑器账本的类别：大乱闘 / 战斗训练。"""
    return "royale" if int(row.get("_book") or 0) == _ROYALE_BOOK \
        else "training"


def _roll_royale_extra(conn, te):
    """大乱闘：说明文写「確率で推薦状」但设计表无概率字段 → 30% 额外 1 张。

    在战斗结算（extend_reward_json）时 roll 一次，结果存
    conn.state["qb_extra_letter"]；回城 _flush_pending 按这个结果实发，
    保证「獲得物一覧」里看到的和实际到账一致。
    """
    row = stage(te) or {}
    if int(row.get("_book") or 0) != _ROYALE_BOOK:
        return 0
    iid = _royale_letter_iid(row)
    if not iid:
        return 0
    import random
    if random.random() >= ROYALE_EXTRA_DROP_RATE:
        conn.state["qb_extra_letter"] = 0
        return 0
    conn.state["qb_extra_letter"] = iid
    _log("> [训练] 大乱闘 %s 额外掉落命中：%s x1（%.0f%%）"
         % (te, iid, ROYALE_EXTRA_DROP_RATE * 100))
    return iid


def extend_reward_json(conn, out):
    """把训练关的说明食材/奖励预览塞进战斗结算 Reward JSON。

    客户端战斗结算的「獲得物一覧」读 EndBattle(202) 的 Reward.items；
    训练关的实际发放仍在回城 `_flush_pending`，这里只填预览，避免
    结算画面空白（2026-10-18 用户实报「回想战斗结束后的获得列表是空的」）。
    """
    qb = conn.state.get("quickbattle")
    if not qb:
        return
    te = int(qb.get("te") or 0)
    items = out.setdefault("items", {})
    for iid, n in _load_food_drops().get(str(te), []):
        iid = int(iid)
        items[iid] = items.get(iid, 0) + int(n)
    row = stage(te) or {}
    for t, i, a in zip(row.get("_rewardType") or [],
                       row.get("_rewardId") or [],
                       row.get("_rewardAmount") or []):
        try:
            t, i, a = int(t or 0), int(i or 0), int(a or 0)
        except (TypeError, ValueError):
            continue
        if t == 2 and i and a:          # 物品；货币/角色不进这个列表
            items[i] = items.get(i, 0) + a
    extra = _roll_royale_extra(conn, te)
    if extra:
        items[extra] = items.get(extra, 0) + 1
    # wa244：整合工具「奖励编辑」的追加物品也进结算预览（实发在回城）。
    try:
        import reward_overrides as RO
        RO.merge_into(items, _reward_kind(row), te)
    except Exception:
        pass


def _grant_food_drops(conn, te):
    """发放该训练关说明文本里的食材（每关每次胜利各 1 个）。

    ★ 2026-10-18 用户："食材也要掉落"。探索指南 2001-2021 的
      `_rewardType/_rushGift` 全 0，说明文里的食材没有挂在任何设计
      奖励字段上。这里用 build_training_food_drops.py 从文本+item 表
      导出的映射在回城结算时补发（每次通关都发，可重复）。
    """
    drops = _load_food_drops().get(str(int(te or 0))) or []
    if not drops:
        return {}
    import items as IT
    got = {}
    for iid, n in drops:
        try:
            iid = int(iid)
            n = int(n or 0)
        except (TypeError, ValueError):
            continue
        if iid <= 0 or n <= 0:
            continue
        IT.grant(conn, iid, n)
        got[iid] = got.get(iid, 0) + n
    if got:
        _log("> [训练] 关卡 %s 说明食材掉落：%s" % (te, got))
    return got


def is_training_trigger(tid):
    """某战斗 trigger 是否属于战斗训练（如 70001..70017）。

    battle.push_end_reward 用它决定打完要不要推 SwitchCity 回城：
    训练战斗不要（客户端自己切回街区并重开面板），剧情战斗要。"""
    tid = int(tid or 0)
    if not tid:
        return False
    for row in _load().values():
        if int(row.get("_trigger") or 0) == tid:
            return True
    return False


def backfill_stars(conn):
    """登录时回填：已通关的训练关补发星级成就（修好之前通关的没授过星）。"""
    import quests as Q
    import achv
    ids = []
    n_clear = 0
    for row in _load().values():
        q = int(row.get("_quest") or 0)
        if q and Q.done(conn, q):
            ids.extend(int(x) for x in (row.get("_stageAchv") or []) if int(x or 0))
            if int(row.get("_type") or 0) == 1:
                n_clear += 1
    # 战斗训练通关计数回填（老存档没这个键时，按已通关的战斗关数补上——
    # 不然戦闘訓練 3471 系的进度会凭空少一截；新档由 on_battle_clear 记账）。
    if not conn.state.get("qb_clear_count") and n_clear:
        conn.state["qb_clear_count"] = n_clear
        _log("> [训练] 回填战斗训练通关计数：%d（戦闘訓練 3471 系进度源）" % n_clear)
    added = achv.grant(conn, ids, silent=True)
    if added:
        _log("> [训练] 回填已通关关卡的星级成就：%s" % added)
    # 战斗说明里的"ドロップ"补发（见 backfill_stage_drops）。
    try:
        backfill_stage_drops(conn)
    except Exception as e:
        _log("! [训练] 说明掉落补发失败：%s %s" % (type(e).__name__, e))
    # 探索指南（本地战斗、无服务器 check 触发器）补完成——修旧版 NEW 残留。
    try:
        heal_tutorial_completions(conn)
    except Exception as e:
        _log("! [训练] 探索指南补完成失败：%s %s" % (type(e).__name__, e))
    return added


def heal_tutorial_completions(conn):
    """探索指南（book=1・_grade=-1）进过场但 quest 未完成 → 补完成。

    ★ 2026-10-18（用户实机：探索指南战斗通过后仍显示 NEW）：
      2001/2002… 的 training_event._trigger 是**客户端本地教程战**
      （38003 等空触发器），旧版胜利结算只找 quest._stepTriggersOnCheck[0]
      → 全为 0，quest 永远停在 Pending，面板 NEW 不消失。
      这些关的完成动作是另一条 atype=1 触发器（42001→38005）。
      只在"进过场（qb_entrance>0）且没有服务器战斗动作"时补，避免误完成
      玩家只是打开过、没打的关；Q.done 幂等。
    """
    import design as D
    import quests as Q
    fixed = 0
    ent = conn.state.get("qb_entrance") or {}
    for te, row in _load().items():
        try:
            if int(row.get("_book") or 0) != 1:
                continue
            if int(row.get("_type") or 0) != 1:
                continue
            if int(row.get("_grade") or 0) != -1:
                continue
            qid = int(row.get("_quest") or 0)
            if not qid or Q.done(conn, qid):
                continue
            if int(ent.get(str(te)) or 0) <= 0:
                continue
            t = D.trigger(int(row.get("_trigger") or 0)) or {}
            if t.get("_aBattleEnable"):
                continue                # 服务器开的战斗关，不在这里补
            tid = _completion_trigger(qid)
            if not tid:
                continue
            D.fire_trigger(conn, tid)
            _grant_food_drops(conn, te)
            fixed += 1
            _log("> [训练] 探索指南 %s 补完成 quest %s（trigger %s）"
                 % (te, qid, tid))
        except Exception as e:
            _log("! [训练] 探索指南 %s 补完成异常：%s %s"
                 % (te, type(e).__name__, e))
    if fixed:
        Q.persist(conn)
    return fixed


def backfill_stage_drops(conn):
    """一次性补发：已通关关卡里"战斗说明"承诺的掉落（2026-10-18）。

    旧 `_grant_stage_rewards` 只发 `_rewardType`（货币/みっしぃ推薦状），
    `_rushGift` 礼盒里比它多出来的部分没发过：
      * 1077 遊撃士・剣の推薦状（说明文 75019/75029 的"ドロップ"）
      * type4 抽取池 79/80（セプチウム）——只在有说明文（_rewardText≠0）
        的关卡补 1 次；无说明文的关卡不补池（避免发未承诺的奖励）。
    每关只补一次，记在 `train_drop_backfill_v1`（SAVE_KEYS 持久化）。
    只补**差额**，不会重复发已经到账的 _rewardType 部分。
    """
    import rewards as RW
    import quests as Q
    done = conn.state.setdefault("train_drop_backfill_v1", [])
    done_set = set(int(x) for x in done if str(x).isdigit())
    added = 0
    for te, row in _load().items():
        try:
            te_i = int(te)
        except (TypeError, ValueError):
            continue
        if te_i in done_set:
            continue
        qid = int(row.get("_quest") or 0)
        if not qid or not Q.done(conn, qid):
            continue
        gid = int(row.get("_rushGift") or 0)
        gb = RW.gift_row(gid) if gid else None
        if not gb:
            continue                    # 无礼盒：没有"说明掉落"可补
        want = {}
        for t, i, a in zip(row.get("_rewardType") or [],
                           row.get("_rewardId") or [],
                           row.get("_rewardAmount") or []):
            t = int(t or 0); i = int(i or 0); a = int(a or 0)
            if t in (1, 2, 3) and i and a:
                want[(t, i)] = want.get((t, i), 0) + a
        extra = {"currency": {}, "items": {}, "roles": {}}
        pools = []
        for t, i, a in zip(gb.get("_typeData") or [],
                           gb.get("_pidData") or [],
                           gb.get("_amountData") or []):
            t = int(t or 0); i = int(i or 0); a = int(a or 0)
            if t == 4:
                if i and a:
                    pools.append((i, a))
                continue
            if t not in (1, 2, 3) or not i or a <= 0:
                continue
            delta = a - want.get((t, i), 0)
            if delta > 0:
                key = {1: "currency", 2: "items", 3: "roles"}[t]
                extra[key][i] = extra[key].get(i, 0) + delta
        # 说明文里写了"ドロップ：…セプチウム"的关卡才补抽取池
        if pools and int(row.get("_rewardText") or 0):
            pid, times = pools[0]
            for _ in range(max(1, int(times))):
                RW.roll_itemdrop_into(pid, extra)
        if extra["currency"] or extra["items"] or extra["roles"]:
            RW.grant_result(conn, extra, tag="训练补发%s" % te_i)
            _log("> [训练] 关卡 %s（quest %s）补发说明掉落：%s"
                 % (te_i, qid, RW.result_summary(extra)))
            added += 1
        done.append(te_i)
        done_set.add(te_i)
    if added:
        Q.persist(conn)
        _log("> [训练] 说明掉落补发完成：%d 关" % added)
    elif done:
        Q.persist(conn)
    return added


def _lesson_trigger(quest, done):
    """教学关（type 0）的"剧情触发器"：自带教学 AVG（14001/14002/…）的那个。

    * 未完成：找 `_aQuestEnabled`(atype=1 完成) + 同任务的 `_aAvgEnabled`
      （如 41001 → 30005，AVG 14001）——推它 = 完成任务 + 客户端播剧情；
    * 已完成（重看）：找 `_cQuestId` 完成条件 + AVG 的（如 30004）。
    找不到返回 0（调用方退回静默完成）。"""
    import design as D
    q = int(quest or 0)
    for key, t in D.table("trigger").items():
        if not t.get("_aAvgEnabled"):
            continue
        if int(t.get("_aQuestId") or 0) != q and int(t.get("_cQuestId") or 0) != q:
            continue
        if done:
            if t.get("_cQuestEnabled") and int(t.get("_cQuestStatus") or 0) == 4:
                return int(key)
        elif t.get("_aQuestEnabled") and int(t.get("_aQuestAtype") or 0) == 1:
            return int(key)
    return 0


def _completion_trigger(qid):
    """该训练任务用哪个触发器完成：check 触发器优先，缺失时找 atype=1。

    ★ 2026-10-18（用户：探索指南战斗通过后仍显示 NEW）：
      探索指南（2001-2021）与部分大乱闘/剧情关的 quest 设计上
      `_stepTriggersOnCheck` 全是 0，但另有一条 `_aQuestEnabled=1 /
      _aQuestAtype=1 / _aQuestId=<qid>` 的完成触发器（如 42001→38005、
      43019→39095、48081→300325）。旧代码只看 stepTriggersOnCheck，
      导致这些关永远完不成 → 训练面板 NEW 不消失、报酬箱不开。
      这里按表序取第一条纯完成动作（排除 AVG/战斗动作，避免重复演出）。
    """
    import design as D
    row = D.quest(qid) or {}
    arr = row.get("_stepTriggersOnCheck") or []
    check = int(arr[0]) if arr and arr[0] else 0
    if check:
        return check
    for key, t in D.table("trigger").items():
        if not t.get("_aQuestEnabled"):
            continue
        if int(t.get("_aQuestAtype") or 0) != 1:
            continue
        if int(t.get("_aQuestId") or 0) != int(qid):
            continue
        if t.get("_aAvgEnabled") or t.get("_aBattleEnable"):
            continue
        return int(key)
    return 0


# 大乱闘（training_event book=2）6 章 = 木・金・土・日・月・火。
# 设计文本（quest._descOnQualify）明确写「木曜日開放」等；水曜日没有章节
# （原版每周四 06:00 换周，周三休）。Python weekday(): 月=0 … 日=6。
_ROYALE_BOOK = 2
_ROYALE_CHAPTER_DOW = {1: 3, 2: 4, 3: 5, 4: 6, 5: 0, 6: 1}
_DOW_NAME = ("月", "火", "水", "木", "金", "土", "日")
_ROYALE_RESET_HOUR = 6


def _royale_dow_at(now, reset_hour=_ROYALE_RESET_HOUR):
    """给定时点属于哪个"业务日星期"（0=月）。pure 函数，测试用。"""
    import datetime as _dt
    return (now - _dt.timedelta(hours=reset_hour)).weekday()


def _royale_today():
    """大乱闘的"今天"（JST 06:00 换日的星期；0=月）。

    ⚠️ 2026-10-20 用户实报："大乱斗过0点会判定到第二天，6点好像又会再
    判定一次"——旧实现直接用日历 weekday：00:00 就换章，06:00 每日复位
    又按新星期算一次，等于一天里换了两次。原版是 **06:00 业务日换日**
    （与每日次数复位一致），这里先把 JST 时间减 6 小时再取星期，
    00:00-05:59 仍算前一天。
    """
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9)))
    return _royale_dow_at(now)


def _royale_open(row):
    """大乱闘章节是否今天开放（JST 06:00 业务日）。非 book2 恒 True。"""
    if int(row.get("_book") or 0) != _ROYALE_BOOK:
        return True
    ch = int(row.get("_chapter") or 0)
    want = _ROYALE_CHAPTER_DOW.get(ch)
    if want is None:
        return True
    return _royale_today() == want


_ROYALE_SLOTS = None
_ROYALE_SLOTS_MTIME = None


def _royale_slots():
    """大乱斗位置 -> mob_group 覆盖（tools/studio/royale_tab.py 写）。

    文件 servers/royale_slots.json：
        {"version":1, "slots": {"<chapter>:<sort>": <mob_group>, ...}}
    按 mtime 热加载；缺键/文件不存在 = 用训练关自己的 trigger 默认组。
    """
    global _ROYALE_SLOTS, _ROYALE_SLOTS_MTIME
    path = os.path.join(_HERE, "royale_slots.json")
    try:
        mt = os.path.getmtime(path)
    except OSError:
        mt = None
    if _ROYALE_SLOTS is not None and _ROYALE_SLOTS_MTIME == mt:
        return _ROYALE_SLOTS
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f) or {}
        slots = d.get("slots") or {}
        _ROYALE_SLOTS = {str(k): int(v) for k, v in slots.items()
                         if int(v or 0)}
    except (OSError, ValueError, TypeError):
        _ROYALE_SLOTS = {}
    _ROYALE_SLOTS_MTIME = mt
    return _ROYALE_SLOTS


def royale_mob_group(chapter, sort, default=0):
    """该位置配置的 mob_group；没有覆盖时返回 default。"""
    try:
        key = "%d:%d" % (int(chapter), int(sort))
    except (TypeError, ValueError):
        return int(default or 0)
    return int(_royale_slots().get(key) or default or 0)


def royale_locked_quests(conn):
    """非当日大乱闘章节的 quest -> status=1(Unstartable)，注入任务同步。

    客户端设计表只有「○曜日開放」文本，不会自己按星期上锁；这里让
    PanelQuickBattle 的阶段项按服务端状态显示为锁定（而非点下去才失败）。
    仅影响返回给客户端的同步副本，不写 conn.state/存档。
    """
    out = {}
    for te, row in _load().items():
        try:
            if int(row.get("_book") or 0) != _ROYALE_BOOK:
                continue
            if _royale_open(row):
                continue
            qid = int(row.get("_quest") or 0)
            if not qid:
                continue
            out[str(qid)] = {"id": qid, "status": 1,
                             "completed_step": 0, "pending_step": 0,
                             "pending_step_data": {}}
        except Exception:
            continue
    return out


def _reply(conn, cmd, uid, intargs, strargs=None):
    """C_TRAINING_EVENT 回包（PlayerTrainingEventClientCmdRT：u32/u64/u32[]/str[]）。"""
    import rpc_ids as R
    conn.push(R.C_TRAINING_EVENT, uint32=[[cmd], list(intargs)],
              uint64=[[uid]], strings=[[strargs or ""]])


def _rush_gift_json(res):
    """Rush 回包的 strargs[0]：GiftBoxResultInfo。

    客户端 `JsonSerializationUtil.DeserializeObject<GiftBoxResultInfo>`
    直接读 currency/item/role 三个字典（`TrainingEventRushGiftEventArgs`）；
    少一个键就是 null → 报告界面 NRE，所以三键永远给全。
    """
    def _d(m):
        return {str(int(k)): int(v) for k, v in (m or {}).items()
                if int(v)}
    return json.dumps({"currency": _d(res.get("currency")),
                       "item": _d(res.get("items")),
                       "role": _d(res.get("roles"))},
                      ensure_ascii=False, separators=(",", ":"))


def _rush_rewards(conn, row, te):
    """自动训练奖励：_rushGift 礼盒优先，退回 _rewardType；返回报告用 dict。

    与战斗胜利的 `_grant_stage_rewards` 同一份奖励，但额外把：
      * 说明食材（_grant_food_drops 实发）
      * 奖励编辑器的追加物品/米拉（RO.grant 实发）
    合并进回包报告，保证「自動訓練」的结果弹窗与实际到账一致。
    """
    import rewards as RW
    res = {"currency": {}, "items": {}, "roles": {}}
    gid = int(row.get("_rushGift") or 0)
    got = RW.resolve_group(gid) if gid else None
    if got:
        RW.merge_into(res, got)
    if not (res["currency"] or res["items"] or res["roles"]):
        # 礼盒缺失/空壳：退回设计表的 _rewardType 数组（同 _grant_stage_rewards）
        for t, i, a in zip(row.get("_rewardType") or [],
                           row.get("_rewardId") or [],
                           row.get("_rewardAmount") or []):
            try:
                t, i, a = int(t or 0), int(i or 0), int(a or 0)
            except (TypeError, ValueError):
                continue
            if i <= 0 or a <= 0:
                continue
            key = {1: "currency", 2: "items", 3: "roles"}.get(t)
            if key:
                res[key][i] = res[key].get(i, 0) + a
    RW.grant_result(conn, res, tag="训练自动%s" % te)
    # 说明食材（本身就会发放；合并进报告）
    drops = _grant_food_drops(conn, te)
    for iid, n in (drops or {}).items():
        res["items"][iid] = res["items"].get(iid, 0) + int(n)
    # 奖励编辑器追加（本身就会发放；合并进报告）
    try:
        import reward_overrides as RO
        kind = _reward_kind(row)
        ov = RO.items(kind, te)
        mira = RO.mira(kind, te)
        if ov or mira:
            RO.grant(conn, kind, te, tag="训练自动")
            for iid, n in ov.items():
                res["items"][iid] = res["items"].get(iid, 0) + int(n)
            if mira:
                res["currency"][16] = res["currency"].get(16, 0) + int(mira)
    except Exception as e:
        _log("! [训练] 自动训练 %s 追加奖励失败：%s %s"
             % (te, type(e).__name__, e))
    return res


def _rollover_daily(conn):
    """战斗训练「挑战次数」按 JST 06:00 每日复位（2026-11-02 用户第 3 条）。

    客户端 `PanelQuickBattle.SetCountLabel` / `GetTrainingRemainCount`
    显示的是 `_dailyTimes − qb_entrance[te]`；旧实现只累加、从不复位，
    序章～终章的 1/2/3/5 次限制打完就永久为 0。

    换日（energy.business_day()，与每日任务/レイド同一边界）时把
    **有次数限制**（`_dailyTimes != -1`）的关卡计数清零；大乱闘/イベント
    等 `-1` 的条目保持不动。首次调用（存档没有 qb_entrance_day）也复位
    一次，避免升级前积下来的旧计数继续压着玩家。

    返回是否发生了复位（调用方负责 persist）。
    """
    import energy as E
    day = int(E.business_day())
    prev = conn.state.get("qb_entrance_day")
    if prev == day:
        return False
    conn.state["qb_entrance_day"] = day
    ent = conn.state.get("qb_entrance")
    if not isinstance(ent, dict):
        conn.state["qb_entrance"] = {}
        return prev is not None
    cleared = []
    for te in list(ent.keys()):
        row = stage(te) or {}
        if int(row.get("_dailyTimes") or -1) != -1:
            ent.pop(te, None)
            cleared.append(te)
    if cleared:
        _log("> [训练] 挑战次数每日复位（JST 06:00，day=%s）：清零 %s 关"
             % (day, len(cleared)))
    return True


def _rush(conn, te):
    """自动训练（Rush）：★3 已达成 + 自動訓練チケット×1 + AP → 直接结算。

    客户端（PanelQuickBattle.RushButtonOnClickAction）在发送前已经检查
    ★3、AP 和 item 98；服务器这里再校验一次，避免伪造请求刷奖励。
    返回 (经验, 报告 dict)；任一条件不满足返回 None（调用方回 RushError）。
    """
    row = stage(te)
    if not row or int(row.get("_type") or 0) != 1:
        _log("! [训练] 自动训练 %s：关卡不存在或不是战斗关" % te)
        return None
    if not _royale_open(row):
        _log("! [训练] 自动训练 %s：该大乱闘章节今天不开放" % te)
        return None
    stars = [int(x) for x in (row.get("_stageAchv") or []) if int(x or 0)]
    acc = conn.state.get("achievements") or {}
    if stars and not all(str(a) in acc for a in stars):
        _log("! [训练] 自动训练 %s：评价★3 未达成" % te)
        return None
    daily = int(row.get("_dailyTimes") or -1)
    ent0 = conn.state.get("qb_entrance") or {}
    if daily != -1 and int(ent0.get(str(te)) or 0) >= daily:
        _log("! [训练] 自动训练 %s：次数已用完（%s/%s）"
             % (te, ent0.get(str(te)) or 0, daily))
        return None
    import energy as E
    ap = int(row.get("_ap") or 0)
    if ap and E.get(conn, 1) < ap:
        _log("! [训练] 自动训练 %s：AP 不足" % te)
        return None
    import items as IT
    if not IT.take(conn, 98, 1):
        _log("! [训练] 自动训练 %s：自動訓練チケット不足" % te)
        return None
    if ap:
        E.spend(conn, 1, ap)
    ent = conn.state.setdefault("qb_entrance", {})
    ent[str(te)] = int(ent.get(str(te)) or 0) + 1
    res = _rush_rewards(conn, row, te)
    xp = int(row.get("_rewardExp") or 0)
    if xp:
        import leveling as LV
        LV.add_xp(conn, xp)
        LV.push_update(conn)
    # 自動訓練也算一次通关：戦闘訓練 3471 系 / 週間 9212 等计数照常累加。
    try:
        import achv as A
        A.on_battle_clear(conn)
        A.on_training_clear(conn, row)
    except Exception as e:
        _log("! [训练] 自动训练 %s 成就计数失败：%s %s"
             % (te, type(e).__name__, e))
    import quests as Q
    Q.persist(conn)
    import rewards as RW
    _log("> [训练] 自动训练 %s：ticket-1 AP-%s exp+%s 奖励%s"
         % (te, ap, xp, RW.result_summary(res)))
    return xp, res


def handle(conn, u32, u64, s32, strs):
    """S_TRAINING_EVENT：cmd = 1 Sync / 2 Execute / 3 Purchase / 4 Rush。"""
    cmd = u32[0][0] if u32 and u32[0] else 0
    uid = u64[0][0] if u64 and u64[0] else 0
    args = u32[1] if len(u32) > 1 else []
    _flush_pending(conn)                # 回到面板 = 在城镇：先结算上一场
    # 2026-11-02 用户第 3 条：挑战次数 JST 06:00 每日复位。
    # 放在 _flush_pending 之后：上一场的入场计数还要给补结算用。
    if _rollover_daily(conn):
        try:
            import quests as _Qroll
            _Qroll.persist(conn)
        except Exception:
            pass

    if cmd == 1:                        # Sync（面板加载；不回就转圈）
        ent = conn.state.get("qb_entrance") or {}
        pur = conn.state.get("qb_purchase") or {}
        payload = json.dumps({"entrance": {str(k): v for k, v in ent.items()},
                              "purchase": {str(k): v for k, v in pur.items()}},
                             ensure_ascii=False)
        _reply(conn, 17, uid, [0], payload)
        # ★ 9021「选关」教学的点火时机 = **依頼面板真正打开**（2026-10-11 凌晨
        #   修正）：曾挂在 9035 完成瞬间 → 用户还在新人訓練面板时依頼一览就
        #   冒出 9021 指示器（与 160 的「次へ」同屏，报"引导乱套"）。
        #   幂等：9035 未完成/9021 已开好或已完成时内部直接跳过。
        try:
            import quests as Q
            Q.quickbattle_tutorial_open(conn)
        except Exception:
            pass

    elif cmd == 2:                      # Execute：开这一关的战斗 / 教程关
        te = int(args[0]) if args else 0
        row = stage(te)
        if not row:
            _reply(conn, 18, uid, [18])     # ExecuteError（客户端弹通用失败）
            _log("! [训练] Execute %s 不存在" % te)
            return
        typ = int(row.get("_type") or 0)
        quest = int(row.get("_quest") or 0)
        trig = int(row.get("_trigger") or 0)
        # ★ 大乱闘按星期开放（2026-10-18 用户："大乱斗按星期还原出来"）。
        #   客户端设计表只有文本「○曜日開放」，不会自己拦；服务器在
        #   Execute 时按 JST 当前星期校验，非当日章节回 ExecuteError。
        if not _royale_open(row):
            ch = int(row.get("_chapter") or 0)
            _reply(conn, 18, uid, [18])
            _log("! [训练] 大乱闘 第%s章 今天（JST 06:00 业务日 %s曜日）"
                 "不开放；该章=%s曜日" % (ch, _DOW_NAME[_royale_today()],
                                        _DOW_NAME[_ROYALE_CHAPTER_DOW[ch]]))
            return
        # 入场次数 +1（面板显示通关/次数用；空表也安全，ContainsKey 兜底 0）
        ent = conn.state.setdefault("qb_entrance", {})
        ent[str(te)] = int(ent.get(str(te)) or 0) + 1
        # ★ 让客户端先"认识"这条任务（513 Start 会建 Quest 对象）——
        #   否则后面的 514 Complete 会被客户端的 HandleCompleteCmd 静默丢弃
        #   （它只在 HasQuest 时才更新），面板就一直显示"未完成"（用户报的问题）。
        import quests as Q
        if quest:
            Q.start(conn, quest)
        # ★ 消耗 AP（EnergyType.Action=1）：每关 _ap 点（如 1012=6）。
        #   客户端点出战时只**查**够不够（PanelQuickBattle.BattleButtonOnClickAction），
        #   扣是服务器的活——之前没扣，用户报"每场战斗理应消耗AP但是没有消耗"。
        #   spend() 会推 513 Update，HUD 立即刷新。
        import energy as E
        E.spend(conn, 1, int(row.get("_ap") or 0))
        _reply(conn, 18, uid, [0, te])
        if typ == 1:
            # 战斗关：推该关的战斗（training_event._trigger 里的 _aBattleEnable）
            conn.state["quickbattle"] = {"te": te, "quest": quest, "trigger": trig}
            import design as D
            t = D.trigger(trig) or {}
            mg = int(t.get("_aBattleMobGroup") or 0)
            if typ == 1 and int(row.get("_book") or 0) == _ROYALE_BOOK:
                mg = royale_mob_group(int(row.get("_chapter") or 0),
                                      int(row.get("_sort") or 0), mg)
            scene = int(t.get("_aBattleScene") or 0)
            # 2026-10-27 用户第 2 条：回想书页战斗使用对应探索地的战斗背景。
            # book1 两组都覆盖：探索指南 2001-2021（chapter=0，原本没有
            # _aBattleEnable → 默认 b01）和回想バトル 2101-2121（chapter=1）；
            # 按 sort 1-21 对应探索地 10501-10521。普通/大乱闘训练不受影响。
            if int(row.get("_book") or 0) == 1:
                _rc = _recollection_scene(te)
                if _rc:
                    scene = _rc
                    _log("> [训练] 回想 %s 使用探索地战斗背景 scene=%s"
                         % (te, scene))
            import battle as B
            B.start_trigger_battle(conn, mg, scene, trigger_id=trig)
            _log("> [训练] 开战：关卡 %s -> quest %s / trigger %s（mob %s scene %s）"
                 % (te, quest, trig, mg, scene))
        else:
            # 教程说明关（type 0，【序章】有効な属性…）：「剧情对话」= 教学 AVG
            # （14001/14002/14003…），挂在专用触发器上（如 41001 → 30005 =
            # _aQuestAtype=1 完成任务 + _aAvgId=14001；已完成后重看用 30004 =
            # C1-完成 + AVG）。推这个触发器：服务器完成任务，客户端播 AVG。
            import design as D
            import quests as Q
            trig2 = _lesson_trigger(quest, Q.done(conn, quest))
            if trig2:
                D.fire_trigger(conn, trig2)
                _log("> [训练] 教学关 %s -> quest %s 剧情触发器 %s（客户端播教学 AVG）"
                     % (te, quest, trig2))
            elif quest and not Q.done(conn, quest):
                Q.complete(conn, quest)
                _log("> [训练] 教程关 %s -> 无剧情触发器，直接完成 quest %s" % (te, quest))
            else:
                _log("· [训练] 关卡 %s（type %s）无战斗，quest %s 已完成或缺失"
                     % (te, typ, quest))

    elif cmd == 3:                      # Purchase：用 BC 买次数（没做）
        _reply(conn, 19, uid, [19])     # PurchaseError
        _log("· [训练] Purchase 未实现（cmd3）")

    elif cmd == 4:                      # Rush：自动训练（掃討）
        te = int(args[0]) if args else 0
        got = _rush(conn, te)
        if got is None:
            _reply(conn, 20, uid, [20])     # RushError（客户端弹通用失败）
            return
        xp, res = got
        # 客户端 HandleRushReplyCmd: intArgs=[errno, trainingEventID, exp]，
        # strArgs[0]=GiftBoxResultInfo；随后弹 QuickBattleRush 奖励报告。
        _reply(conn, 20, uid, [0, te, xp], _rush_gift_json(res))


def after_battle(conn, battle_tid):
    """战斗收尾钩子（battle._after_story_battle 调）：快速战斗胜利 -> 完成任务。

    该关战斗的 trigger_id 对上 conn.state["quickbattle"].trigger 才处理：
    补推 quest._stepTriggersOnCheck[0]（如 30059：atype1 完成 + reward）。
    """
    qb = conn.state.get("quickbattle")
    if not qb or int(qb.get("trigger") or 0) != int(battle_tid or 0):
        return []
    conn.state.pop("quickbattle", None)
    # ★ 星级评价：通关就授予该关的 _stageAchv（每关 3 颗星节点；
    #   客户端 poll 成就时取走 → 面板点亮 + 弹"実績解除"横幅）。
    try:
        srow = stage(int(qb.get("te") or 0)) or {}
        stars = [int(x) for x in (srow.get("_stageAchv") or []) if int(x or 0)]
        if stars:
            import achv
            achv.grant(conn, stars)
    except Exception:
        srow = {}
    # ★ 戦闘訓練通关计数（戦闘訓練 3471 系 + 日间 9111）＋进度刷新
    try:
        import achv as _A
        _A.on_battle_clear(conn)
    except Exception:
        pass
    # ★ 全表挂钩批次：週間 9212（戦闘訓練 100 回）+ 9528/9542
    #   （序章 -HARD- バトル 3/10；_difficulty=1 + _sort 3/10 判定）
    try:
        import achv as _AT
        _AT.on_training_clear(conn, srow)
    except Exception:
        pass
    # ★ 新人訓練 37「37 戦闘訓練回想バトル 2回挑戦」= cum_recollect
    #   （2026-10-27 用户第 3 条：已完成 42101/42102/42103 三场回想但 37 不动）。
    #   回想战斗 = training_event book=1 且 _chapter>0（探索指南是 _chapter=0）；
    #   每胜一场 +1（"2回挑戦"，重打同一关也算）。
    try:
        if int(srow.get("_book") or 0) == 1 and int(srow.get("_chapter") or 0) > 0:
            import achv as _ARC
            _ARC.bump(conn, "cum_recollect", 1)
            _log("> [训练] 回想战斗通关：cum_recollect +1（新人訓練 37）")
    except Exception:
        pass
    # ★ 分隊（玩家）经验 = 关卡设计行的 _rewardExp（2026-10-11 用户实机：
    #   "完成序章战斗5，说明界面显示经验值450，却只给了40"——450 正是
    #   training_event 1006 的 _rewardExp，之前导出丢了这字段、我临时用敌人
    #   provide exp 顶上（40）→ 现在按设计值发）。
    #   ⚠️ 等级横幅时机（用户 2026-10-11："放 S 技击杀瞬间就弹升级横幅，
    #   应该在战斗结束返回城镇后再出现，通用逻辑"）：这里只**入账**，
    #   513 等级推送延后到客户端发 107(EndReward) 时由
    #   battle.push_end_reward 统一补推——击杀瞬间推 = 横幅在战斗中弹出。
    try:
        xp = int(srow.get("_rewardExp") or 0)
        if xp:
            import leveling as LV
            LV.add_xp(conn, xp)
            conn.state["player_level_push_pending"] = True
            _log("> [训练] 关卡 %s 分隊经验 +%s（现 Lv%s；等级推送延后到战斗结束）"
                 % (qb.get("te"), xp, LV.level_of(conn)))
    except Exception:
        pass
    import design as D
    qid = int(qb.get("quest") or 0)
    check = _completion_trigger(qid)
    # 2026-10-12 深夜10（用户："打完S技立刻弹推荐状窗口，理应在返回城镇后
    # 弹出"）：完成 quest + 礼盒（推荐状等）**挂起**，等客户端回到街区、
    # 训练面板重开（S_TRAINING_EVENT）时再结算——见 _flush_pending。
    conn.state["qb_pending"] = {"te": int(qb.get("te") or 0), "quest": qid,
                                "check": check}
    if not check:
        _log("! [训练] quest %s 没有任何完成触发器，回城结算时无法落账" % qid)
    else:
        _log("> [训练] 关卡 %s 战斗结束：结算挂起（回城/重开面板时补推 check %s）"
             % (qb.get("te"), check))
    return [(qid, check)]


def _grant_stage_rewards(conn, srow):
    """发该关奖励：优先打开 _rushGift 礼盒，退回 _rewardType 数组。

    ★ 2026-10-18（用户："2章第25场的战斗说明里的东西没获取到（推荐状那些）"）：
      training_event._rushGift 指向该关的**完整奖励礼盒**（1225 → giftbox
      1141225）。直接槽 = _rewardType 货币/みっしぃ推薦状的超集，另外还包含
      战斗说明文（75019/75029「ドロップ：遊撃士・剣の推薦状、フレンド支援
      チケット、セプチウム」）对应的：
        * item 1077 遊撃士・剣の推薦状 ×1~5（按章递增）
        * type4 抽取池 79/80 → セプチウム ×1~4
      旧实现只发 _rewardType，这两类整段漏掉（日志 12:24:34 关卡 1225
      只发了 1400 米拉 + 1117×6，没有 1077/セプチウム）。
      现在优先按礼盒全内容发放；礼盒缺失/空壳的关卡才退回旧数组。
    """
    gid = int(srow.get("_rushGift") or 0)
    if gid:
        import rewards as RW
        if RW.gift_row(gid):
            res = RW.resolve_group(gid)
            if res and (res["currency"] or res["items"] or res["roles"]):
                RW.grant_result(conn, res, tag="训练礼盒%s" % gid)
                _log("> [训练] 关卡礼盒 %s 发放：%s"
                     % (gid, RW.result_summary(res)))
                return
    types = srow.get("_rewardType") or []
    ids = srow.get("_rewardId") or []
    amts = srow.get("_rewardAmount") or []
    for k in range(min(len(types), len(ids), len(amts))):
        try:
            t = int(types[k] or 0)
            i = int(ids[k] or 0)
            a = int(amts[k] or 0)
        except (TypeError, ValueError):
            continue
        if i <= 0 or a <= 0:
            continue
        try:
            if t == 1:
                import currency as C
                C.grant(conn, i, a)
                _log("> [训练] 关卡奖励：货币 %s +%s" % (i, a))
            elif t == 2:
                import items as IT
                IT.grant(conn, i, a)
                _log("> [训练] 关卡奖励：物品 %s x%s" % (i, a))
            elif t == 3:
                import player_data as PD
                for _ in range(a):
                    PD.grant_role(conn, i)
                import handlers as H
                H.push_role_sync(conn)
                _log("> [训练] 关卡奖励：角色 %s x%s" % (i, a))
        except Exception as e:
            _log("! [训练] 关卡奖励发放失败：type%s id%s x%s %s"
                 % (t, i, a, type(e).__name__))


def _flush_pending(conn):
    """把上一场战斗挂起的结算补上（回城/重开训练面板时调用）。

    ★ 完成 quest（check 触发器 → 礼盒授予，含推荐状）+ 关卡表奖励都在这里
    发——客户端收 SyncSuccess 时 CheckQuestIsCompletedAndShowReward 看到
    Completed，报酬报告在**城镇**里弹（而不是战斗结算链里）。
    """
    pend = conn.state.pop("qb_pending", None)
    if not pend:
        return
    te = int(pend.get("te") or 0)
    qid = int(pend.get("quest") or 0)
    # 旧挂起项/无 check 设计关（42001/43019/48081 等）：回城时再解析一次
    # 完成触发器（见 _completion_trigger）。
    check = int(pend.get("check") or 0) or _completion_trigger(qid)
    try:
        _grant_stage_rewards(conn, stage(te) or {})
    except Exception:
        pass
    try:
        _grant_food_drops(conn, te)
    except Exception as e:
        _log("! [训练] 关卡 %s 食材掉落发放失败：%s %s"
             % (te, type(e).__name__, e))
    # wa244：奖励编辑器的追加物品/米拉（结算里预览过，这里实发）。
    try:
        import reward_overrides as RO
        _row = stage(te) or {}
        RO.grant(conn, _reward_kind(_row), te, tag="训练关卡")
    except Exception as e:
        _log("! [训练] 关卡 %s 追加奖励发放失败：%s %s"
             % (te, type(e).__name__, e))
    # 大乱闘 30% 额外推荐状（结算时 roll 好、存 qb_extra_letter）
    extra = int(conn.state.pop("qb_extra_letter", 0) or 0)
    if extra:
        try:
            import items as IT
            IT.grant(conn, extra, 1)
            _log("> [训练] 大乱闘 额外掉落到账：%s x1" % extra)
        except Exception as e:
            _log("! [训练] 大乱闘 额外掉落发放失败：%s %s"
                 % (type(e).__name__, e))
    if qid and check:
        if conn.state.setdefault("quests", {}).get(str(qid), {}).get("check_fired"):
            return
        try:
            import design as D
            D.fire_trigger(conn, check)      # atype1 -> 完成 quest + 礼盒奖励
            _log("> [训练] 关卡 %s 回城结算：补推 check %s（完成 quest %s）"
                 % (te, check, qid))
        except Exception as e:
            _log("! [训练] 关卡 %s 回城结算失败：%s %s"
                 % (te, type(e).__name__, e))
    elif qid:
        _log("! [训练] 关卡 %s 回城结算：quest %s 无 check 触发器" % (te, qid))
