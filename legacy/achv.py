"""成就（実績）服务器侧：init 列表 / 结果推送 / 轮询 / 领奖。

wire（AchievementModel + PlayerAchievement 反编译考证）：
    客户端 -> 服务器：InitData=17 / Poll=18 / Reward=19[id] / RewardAll=20 /
                      RoleExchangeData=21
    服务器 -> 客户端：InitData=33 / Result=34 / Empty=35 / Reward=36 /
                      RewardAll=37 / RoleExchangeData=38
    回包桶：u32=[[cmd],[errno]] , u64=[[id 原样回显]] , strings=[[json]]
    InitData json：{"flag":1|2|4|8|16, "point":0,
                    "achieved":[{"id":X,"time":T}], "reward":[未领取的 id],
                    "percentage":[{"id":X,"per":P}], "expiration":[]}
        ⚠️ flag 必须带 8(HasPercentage)——客户端逐位门控，缺位则 percentage
        整段被丢（训练特别评价赏 0% 的根因，2026-10-11 修）。
    Result json：[{"type":1(Gained),"data":{"id":X,"v1":T}}]
        type: 1=Gained(AddAchieved+AddHasReward) / 3=PercentageChanged
        (UpdatePercentage，実績页达成率当场刷新) / 4=Expired(跨天重置)。
    Reward 回包 json = **裸整数**（achv id 的原样回显）；客户端据此 RemoveHasReward
        （IsUnrewarded=false -> 界面显示"已领取"）。
    Poll：有排队结果回 34，否则回 35（客户端拿到 35 后隔 5 秒再轮询，循环）。

状态（存档）：conn.state["achievements"] = {str(id): time}；
    conn.state["achv_rewarded"] = [已领奖的 id]；
    conn.state["achv_pending"] = [没播给客户端的结果 id]（临时，不持久化）。
快速战斗（战斗训练）通关时授予该关的 _stageAchv 星（training.after_battle 调）。
"""
import json
import os
import time as _t

import server_config as SC

_HERE = os.path.dirname(os.path.abspath(__file__))
_META = None


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _load_meta():
    """achv_meta.json：{"rewarded_ids": [有奖励的成就 id…]}（build_achv_meta.py 导出）。"""
    global _META
    if _META is None:
        try:
            with open(os.path.join(_HERE, "achv_meta.json"), encoding="utf-8") as f:
                _META = json.load(f)
        except (OSError, ValueError):
            _META = {}
    return _META


def has_reward(aid):
    return int(aid) in set(_load_meta().get("rewarded_ids") or [])


def reward_of(aid):
    """奖励行 [r_type, r_id, r_amount]（achv_meta.json 的 rewards；缺省 None）。"""
    r = (_load_meta().get("rewards") or {}).get(str(int(aid)))
    return r


def point_of(aid):
    """成就的奖杯分数（design achievement 的 r_point；achv_meta.json 的 points）。"""
    return int((_load_meta().get("points") or {}).get(str(int(aid))) or 0)


def total_point(conn):
    """已达成成就的奖杯分数合计（手账右上角）。"""
    acc = conn.state.get("achievements") or {}
    pts = _load_meta().get("points") or {}
    return sum(int(pts.get(str(k)) or 0) for k in acc)


def _grant_reward(conn, aid):
    """领奖时真正发奖励（原来只记"已领"、不发东西 = 用户报"领了没到账"）。

    r_type 与客户端 Achievement.RewardName 同源：
      1 = 货币（r_id=CurrencyType：1=BC/16=米拉/32-38=耀晶片）
          → currency.grant；BC 时客户端余额事件会自动弹
          「ブレイサーコイン X枚ゲット」（GlobalCarouselHandler type 7）。
      2 = 物品（r_id = item id，如 レベル達成 系列的 79001）→ items.grant；
      3 = 角色（r_id = role id，如新人訓練 9502 → 69）→ player_data.grant_role
          + push_role_sync（否则客户端看不到新角色）；
      6 = 体力。其它类型暂未实现（记录日志，先记已领）。
    """
    r = reward_of(aid)
    if not r:
        _log("> [成就] 领奖 %s：无奖励数据（achv_meta.json 里没有）" % aid)
        return
    rt, rid, amt = int(r[0]), int(r[1]), int(r[2])
    try:
        if rt == 1:
            import currency as C
            C.grant(conn, rid, amt)
            _log("> [成就] 领奖 %s：货币 %s +%s" % (aid, rid, amt))
        elif rt == 2:
            import items as IT
            IT.grant(conn, rid, amt)
            _log("> [成就] 领奖 %s：物品 %s x%s" % (aid, rid, amt))
        elif rt == 3:
            # 角色奖励（如新人訓練 9502 → 角色 69）：入账 + 推 role sync，
            # 否则客户端看不到新角色（与 design.exec_trigger 的角色分支同款）。
            import player_data as PD
            if PD.grant_role(conn, int(rid)):
                import handlers as H
                H.push_role_sync(conn)
                _log("> [成就] 领奖 %s：角色 %s 加入（已推 role sync）" % (aid, rid))
            else:
                _log("> [成就] 领奖 %s：角色 %s 已拥有（跳过）" % (aid, rid))
        elif rt == 6:
            import energy as E
            E.set_energy(conn, rid, E.get(conn, rid) + amt)
            _log("> [成就] 领奖 %s：体力 %s +%s" % (aid, rid, amt))
        else:
            _log("> [成就] 领奖 %s：奖励类型 %s 未实现（r=%s/%s/%s），先记已领"
                 % (aid, rt, rt, rid, amt))
    except Exception as e:
        _log("! [成就] 领奖 %s 发奖失败：%s %s" % (aid, type(e).__name__, e))


def _persist(conn):
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass


def grant(conn, ids, silent=False):
    """授予成就（去重）：记账 + 入待播队列（客户端 poll 时推 Result）。

    silent=True 时不入队（只记账）——登录回填用，避免一登录弹一堆横幅。"""
    acc = conn.state.setdefault("achievements", {})
    pend = conn.state.setdefault("achv_pending", [])
    added = []
    now = int(_t.time())
    for raw in ids or []:
        try:
            i = int(raw)
        except (TypeError, ValueError):
            continue
        if not i or str(i) in acc:
            continue
        old_point = total_point(conn)
        acc[str(i)] = now
        if not silent:
            pend.append({"t": 1, "id": i, "v1": now})   # 1 = Gained
            # 2 = PointIncreased：v1=旧总分 v2=新总分（客户端 UpdatePoint 要求
            # 当前值等于 v1 才更新，必须按顺序链式下发）。
            new_point = total_point(conn)
            if new_point != old_point:
                pend.append({"t": 2, "id": i,
                             "v1": old_point, "v2": new_point})
        # 日/週実績的"累计完成数"计数（9242【日実績】100回 / 9532 毎日実績15回 /
        # 9322【週実績】40回）。换期重置后再达成会再次入账（语义=完成次数）。
        if i in DAILY_ALL_IDS:
            c = conn.state.setdefault("achv_cum", {})
            c["cum_daily_done"] = int(c.get("cum_daily_done") or 0) + 1
        elif i in WEEKLY_ALL_IDS:
            c = conn.state.setdefault("achv_cum", {})
            c["cum_weekly_done"] = int(c.get("cum_weekly_done") or 0) + 1
        added.append(i)
    if added:
        _persist(conn)
        _log("> [成就] 授予 %s%s" % (added, "（静默回填）" if silent else "（待客户端轮询取走）"))
        # 有奖 + 带通知文案的成就 → 往通知列表塞一条（design 行
        # _achvNotification，如 3001→5203001「【実績】「レベル達成 - Ⅰ」
        # 報酬が受取可能です。」）。通知有自己的 poll 变更队列（notifications.py），
        # 客户端会弹快速栏横幅 + 未读角标 + 通知面板条目。
        try:
            import notifications as NF
            for i in added:
                nid = (_load_meta().get("notifications") or {}).get(str(i))
                if nid and has_reward(i):
                    NF.add(conn, nid)
        except Exception:
            pass
    return added


# ---------------------------------------------------------------------------
# 「レベル達成」系列（分隊レベル milestones，用户报"达成2级但成就未完成"）
# ---------------------------------------------------------------------------
# 数据（design_7 achievement 表 + text 表逐行核对）：
#   レベル達成-Ⅰ(3001) = レベル2達成 … レベル達成-ⅩＬⅨ(3049) = レベル50達成；
#   3050..3059 = レベル51..60；4860..4909 = レベル61..110。
#   这些行的 _achvTrigger = 0（无条件、恒可见），达成与否完全由服务器授予
#   （客户端只从 server 的 achieved 列表渲染）——官方在升级时授予，我们缺
#   这段链路。奖励类型为道具（r_type 2，如 79001..79010 → 121），领奖走
#   items.grant（见 _grant_reward）。

def level_achv_id(lv):
    """分隊レベル -> レベル達成 成就 id（不在 2..110 返回 0）。"""
    lv = int(lv)
    if 2 <= lv <= 50:
        return 3001 + (lv - 2)
    if 51 <= lv <= 60:
        return 3050 + (lv - 51)
    if 61 <= lv <= 110:
        return 4860 + (lv - 61)
    return 0


def sync_level(conn, silent=False):
    """按当前分隊レベル把 2..N 的「レベル達成」成就全部补授（幂等）。

    升级时实时调用（silent=False → 入待播队列，客户端 poll 到会弹
    「実績達成」横幅）；登录自愈调用（silent=True → 只记账，实績列表
    直接显示已达成/可领取）。返回本次新授予的 id 列表。
    """
    try:
        import leveling as LV
        lv = LV.level_of(conn)
    except Exception:
        return []
    ids = [level_achv_id(n) for n in range(2, int(lv) + 1)]
    return grant(conn, [i for i in ids if i], silent=silent)


# ---------------------------------------------------------------------------
# 「新人訓練」（achvType 5：9501..9550 顺序链）
# ---------------------------------------------------------------------------
# 客户端 UITutorialAchievement（quickbar「新人訓練」按钮 → Button_TutorialQuest）
# 从 DesignAchievementForm.TutorialList 里按序取**第一个未达成**的成就来显示：
#   标题（如「01 3人でチームを組む」）/ 達成率 = achv.Percentage（InitData 的
#   percentage 列表）/ 奖励（ミラ等）/「受取」= achv.IsUnrewarded。
# 达成与可领全看服务器 InitData 的 achieved / reward 列表——原服务器按玩法
# 事件逐条授予；我们按可判定的状态补授（能判一条接一条）。
# 链（design achievement 表全行核对；_achvPreceding 顺序）：
#   01=9501 组3人队 / 02=9502 quest160「市区地図作成」完成 / 03=9503 战斗训练
#   【序章】バトル(5) / 04=9504 クオーツ強化3回 / 05=9505 熟練度訓練5回 /
#   06=9506 支援で6キャラクターゲット（**抽卡获得6角色**，2026-10-12 深夜9
#   标题文本实锤；原注释"支援6人"写错）/ 07=9507 総戦力1200 /（后面是探索地等）。
# 2026-10-11 实机：用户编成 3 人队后开面板仍是「達成率 0% + 受取灰」。

def sync_tutorial(conn, silent=False):
    """按当前状态补授新人訓練成就（幂等）。返回本次新授予的 id 列表。

    silent=True（登录自愈，随 InitData 下发）；False（实时路径，客户端
    轮询取走会弹「実績達成」横幅）。实时调用点：编成保存（handlers 266）、
    任务完成（quests.complete 尾部）。
    """
    ids = []
    # 9501「01 3人でチームを組む」= 出战队伍 ≥3 人
    try:
        if len(conn.state.get("deploy") or []) >= 3:
            ids.append(9501)
    except Exception:
        pass
    # 9502「02 クエスト「市区地図作成」完成」= quest 160 完成
    try:
        import quests as _Q
        if _Q.done(conn, 160):
            ids.append(9502)
    except Exception:
        pass
    # 9503「03 戦闘訓練【序章】バトル（5）完成」= 快速战斗训练关 41006 完成
    #   （04 クオーツ強化3回 起需要强化/结算计数，暂不接）
    try:
        import quests as _Q2
        if _Q2.done(conn, 41006):
            ids.append(9503)
    except Exception:
        pass
    # 10/30/41/50：分隊レベル 7/12/18/20（升级点 energy.level_up → 这里）
    try:
        import leveling as _LV
        _lv = int(_LV.level_of(conn))
        for _aid, _need in ((9510, 7), (9530, 12), (9541, 18), (9550, 20)):
            if _lv >= _need:
                ids.append(_aid)
    except Exception:
        pass
    # 18/40：シナリオ【序章】完了 = quest 107 / 【一章】完了 = quest 206
    # （一章完成为什么绑 206：design 触发 3622=quest206 完成 = 一章终，
    #   二章区域成就解锁门闩同源——见 README §⑮-17）
    try:
        import quests as _Q3
        if _Q3.done(conn, 107):
            ids.append(9518)
        if _Q3.done(conn, 206):
            ids.append(9540)
    except Exception:
        pass
    return grant(conn, ids, silent=silent)


# ---------------------------------------------------------------------------
# 可判定进度的成就（2026-10-11 用户报"训练一次/拿到3星角色/训练评价都还是 0%"）
# ---------------------------------------------------------------------------
# 客户端达成率 = InitData 的 percentage 列表；没列出的=0%。服务器能数的三类：
#   1) 熟練度訓練回数（train_count）→ 9505/9514/9527/9544（5/20/35/60 回）；
#   2) 角色稀有度拥有数（role 表 _rarity）→ ランク★3-Ⅰ..Ⅵ(3061..3066, 5..50) /
#      ランク★4-Ⅰ..Ⅵ(3071..3076, 2..25)；
#   3) 章节训练评价（该章所有关卡的 _stageAchv 星节点达成数）→ X0001/2/3 =
#      45/82/90（如 100001/100002/100003 = 序章，110001.. = 一章）。组 id
#      (`_chapterAchvGroup`, 序章=1000) × 100 + 1 = 奖励行基号。
TRAIN_COUNT_ACHVS = ((9505, 5), (9514, 20), (9527, 35), (9544, 60))
RARITY_ACHVS = ((3061, 3, 5), (3062, 3, 10), (3063, 3, 20), (3064, 3, 30),
                (3065, 3, 40), (3066, 3, 50),
                (3071, 4, 2), (3072, 4, 6), (3073, 4, 10), (3074, 4, 15),
                (3075, 4, 20), (3076, 4, 25))
# 「熟練度訓練 Ⅰ-Ⅹ」(3121..3130，check=10/30/60/100/160/250/400/800/1500/3000 回)
# —— 与新人訓練 9505 系共用 train_count。注意：这 10 条的 design _achvTrigger=3604
#   （= quest 151「メゾン・イメルダの手配魔獣」完成）——**做完那个早期依頼前，
#   客户端 IsTriggerPass 会把它们从実績列表里滤掉**（设计如此，不是 bug）。
PROF_TRAIN_TIERS = ((3121, 10), (3122, 30), (3123, 60), (3124, 100), (3125, 160),
                    (3126, 250), (3127, 400), (3128, 800), (3129, 1500), (3130, 3000))
# 「キャラクター訓練 Ⅰ-Ⅹ」(3101..3110，check=5/15/30/50/80/120/180/300/500/1000)。
# ⚠️ 近似：原版 キャラクター訓練 与 熟練度訓練 是两个动作，我们目前只有 261
#   （熟練度訓練）一个训练入口——现按同一事件双计数，实机确认新接口后再拆。
CHAR_TRAIN_TIERS = ((3101, 5), (3102, 15), (3103, 30), (3104, 50), (3105, 80),
                    (3106, 120), (3107, 180), (3108, 300), (3109, 500), (3110, 1000))
# 「戦闘訓練 Ⅰ-Ⅶ」(3471..3477，check=10/50/100/200/450/800/2000 次通关)。
QB_CLEAR_TIERS = ((3471, 10), (3472, 50), (3473, 100), (3474, 200),
                  (3475, 450), (3476, 800), (3477, 2000))
# 日間「基礎挑戦」13 条（parent 911「基礎挑戦」← 91「日間」，_achvExpire=1 逐日重置）。
# 每条 = (成就id, 计数 key, 需要次数)——check 数来自 design 行。
# 系统未实装的计数（キャラ支援/船内製作/遠征/イベント探索/毎日クエスト）先把
# 计数管道铺好，等对应玩法实装后调用 on_daily() 即生效。
DAILY_ACHVS = (
    (9110, "d_explore", 1),    # 探索地攻略 1 回（副本摸球通关）
    (9111, "d_battle", 3),     # 戦闘訓練 3 回
    (9112, "d_support", 3),    # キャラクター要請 3 名（支援系统，未实装）
    (9113, "d_char", 2),       # キャラクター訓練 2 回
    (9114, "d_prof", 3),       # 熟練度訓練 3 回
    (9115, "d_quartz", 1),     # クオーツ強化 1 回
    (9116, "d_airship", 2),    # 船内製作 2 回（未实装）
    (9117, "d_expedition", 2),  # 【遠征】探索地攻略 2 回（未实装）
    (9118, "d_event_exp", 1),  # 【イベント】探索地攻略 1 回（未实装）
    (9119, "d_quest", 2),      # 毎日クエスト 2 回（未实装）
    (9120, "d_shop", 1),       # 特販ショップで買い物 1 回
    (9121, "d_ap", 1),         # APチャージ 1 回
)
# —— 日間「中級挑戦」10 条（母组 913，check 来自 design；全部 expire=1）——
DAILY_MID_ACHVS = (
    (9130, "d_explore", 3),    # 探索地攻略 3 回
    (9131, "d_battle", 10),    # 戦闘訓練 10 回
    (9132, "d_role_get", 10),  # キャラクターを10人獲得（grant_role 计数）
    (9133, "d_named", 5),      # 指名召集で5人獲得（指名要請，未实装）
    (9134, "d_char", 20),      # キャラクター訓練 20 回
    (9135, "d_airship", 6),    # 船内生産 6 回（未实装）
    (9136, "d_expedition", 4),  # 【遠征】探索地攻略 4 回（未实装）
    (9137, "d_tournament", 4),  # 武術大会参戦 4 回（未实装）
    (9138, "d_event_exp", 2),  # 【イベント】探索地攻略 2 回（未实装）
    (9139, "d_raid", 2),       # レイドバトル参加 2 回（レイド未实装）
)
# —— 日間「上級挑戦」5 条（母组 915；レイドの貢献 9156-58 单列）——
DAILY_UP_ACHVS = (
    (9150, "d_material", 150),  # 探索で150個素材を集める（采掘/破坏箱入账计数）
    (9151, "d_accessory", 3),  # アクセサリーを3個入手（装備品系统，未实装）
    (9152, "d_cooking", 5),    # 調理室で料理5個生産（船内調理，未实装）
    (9153, "d_mira", 200000),  # ミラ 20万獲得（currency 16 收入累计）
    (9154, "d_awaken", 1),     # キャラクター覚醒 1 回（覚醒系统，未实装）
)
# レイドの貢献 Ⅰ-Ⅲ（9156-58，_achvTrigger=3611=quest 204，逐日）：
#   当日レイド総ダメージ门槛 30万/100万/300万。
DAILY_RAID_TOTAL_TIERS = ((9156, 300000), (9157, 1000000), (9158, 3000000))
# 「究極への挑戦」武人の証明 Ⅰ-Ⅷ（9170-77，_achvTrigger=3611=quest 204，逐日）：
#   **单场**レイドバトル伤害门槛 3015万/3020万/…/3050万。列表本身也要 quest 204
#   完成才会显示（客户端 IsTriggerPass 门控，连条目都看不见——用户当前状态）。
RAID_SINGLE_TIERS = ((9170, 30150000), (9171, 30200000), (9172, 30250000),
                     (9173, 30300000), (9174, 30350000), (9175, 30400000),
                     (9176, 30450000), (9177, 30500000))
# 日间本体（meta）：9122 本日の日課=基础≥10 / 9140 中級挑戦=中级≥8 /
#   9160 遊撃士の本職=基础+中级+上级合计≥28。
DAILY_META_ACHVS = (9122, 9140, 9160)
# 跨天要整体重置的全部日间成就 id（含 meta 与レイド系）
DAILY_ALL_IDS = (frozenset(a for a, _, _ in DAILY_ACHVS)
                 | frozenset(a for a, _, _ in DAILY_MID_ACHVS)
                 | frozenset(a for a, _, _ in DAILY_UP_ACHVS)
                 | frozenset(a for a, _ in DAILY_RAID_TOTAL_TIERS)
                 | frozenset(a for a, _ in RAID_SINGLE_TIERS)
                 | frozenset(DAILY_META_ACHVS))

# ---------------------------------------------------------------------------
# 全表挂钩批次（2026-10-11 晚）——「剩下成就表未挂钩的条目全部修复」
# ---------------------------------------------------------------------------
# 一张 (成就id, 计数键, 需要数量) 大表。作用域**由键决定**：
#   "w_*"   逐周重置（conn.state["achv_weekly"]["counts"][key]）
#   "m_*"   逐月重置（conn.state["achv_monthly"]["counts"][key]）
#   其余     永久累计（conn.state["achv_cum"][key]，bump() 写）
# 特殊键（不用 bump，直接现算）：
#   "members"         = 拥有角色总数（player_data.roles_owned）
#   "rarity4/5/6"     = _rarity 拥有数（_owned_rarity）
#   "dgn_first"       = 探索地首通 section 去重数（dgn_cleared 集合）
#   "raid_best_all" / "raid_total_all" / "raid_battles_all" = raid_all 三项
#   "raid_best_week"/"raid_total_week" = 当周レイド（Weekly 的 raid dict）
# 未实装系统的键（覚醒/遠征/船内/ギルド/料理/クオーツ強化…）先把管道铺好：
# 对应玩法实装后在该事件处调 bump(conn, "<key>") 即自动授予。
# 条目跨度：3077-3097 / 3201-3230 / 3441-3500 / 4001-4040 / 9210-9322 /
# 9504-9549（新人訓練补充段）。期间活动実績（94xx-11930、500001-8）的
# design 门闩 trigger 3600 = **分隊Lv≥999**（永不可达）——官方故意关的
# 已终了活动，不挂（挂上也永远隐藏）。
TIER_ACHVS = (
    # —— チームメンバー数（role 拥有总数）——
    (3091, "members", 2), (3092, "members", 10), (3093, "members", 30),
    (3094, "members", 60), (3095, "members", 100), (3096, "members", 150),
    (3097, "members", 300),
    # —— 新探索地攻略（首通去重）——
    (3201, "dgn_first", 5), (3202, "dgn_first", 15), (3203, "dgn_first", 30),
    (3204, "dgn_first", 50), (3205, "dgn_first", 75), (3206, "dgn_first", 100),
    (3207, "dgn_first", 150), (3208, "dgn_first", 200), (3209, "dgn_first", 250),
    (3210, "dgn_first", 300),
    # —— S評価（管道：副本结算等级，模拟至今无 rank 数据）——
    (3221, "cum_dgn_s", 5), (3222, "cum_dgn_s", 15), (3223, "cum_dgn_s", 30),
    (3224, "cum_dgn_s", 50), (3225, "cum_dgn_s", 75), (3226, "cum_dgn_s", 100),
    (3227, "cum_dgn_s", 150), (3228, "cum_dgn_s", 200), (3229, "cum_dgn_s", 250),
    (3230, "cum_dgn_s", 300),
    # —— 隠し 1-8（3441-3449）——
    (3441, "cum_medic", 20),        # 异常状态解除药 20 回（战斗道具，未模拟）
    (3442, "cum_ko", 50),           # 我方戦闘不能 50 回（管道）
    (3443, "cum_trap", 50),         # 迷宫陷阱 50 回（管道）
    (3444, "cum_destroy", 1000),    # 迷宫オブジェクト破坏 1000 回（采掘/破坏箱）
    (3445, "cum_gold", 1),          # 金宝箱（管道）
    (3446, "cum_awaken_fail", 20),  # 覚醒失败 20（管道）
    (3447, "cum_awaken15", 1),      # ★1→★5 覚醒（管道）
    (3449, "cum_raid_zero", 1),     # レイド 0 伤害结束（管道）
    # —— 武術大会参戦（管道）——
    (3481, "cum_tournament", 10), (3482, "cum_tournament", 50),
    (3483, "cum_tournament", 150), (3484, "cum_tournament", 500),
    (3485, "cum_tournament", 1000), (3486, "cum_tournament", 2000),
    (3487, "cum_tournament", 5000),
    # —— レイドバトルの技/参戦/貢献（永久累计；on_raid 更新 raid_all）——
    (3491, "raid_best_all", 50000), (3492, "raid_best_all", 120000),
    (3493, "raid_best_all", 240000), (3494, "raid_best_all", 400000),
    (3495, "raid_best_all", 900000),
    (3496, "raid_battles_all", 10), (3497, "raid_battles_all", 60),
    (3498, "raid_battles_all", 300),
    (3499, "raid_total_all", 1000000), (3500, "raid_total_all", 10000000),
    # —— ギルド（trig 3613=quest 103；系统未实装，纯管道）——
    (4001, "cum_guild_lv", 1), (4002, "cum_guild_lv", 2), (4003, "cum_guild_lv", 3),
    (4004, "cum_guild_lv", 4), (4005, "cum_guild_lv", 5), (4006, "cum_guild_lv", 6),
    (4007, "cum_guild_lv", 7), (4008, "cum_guild_lv", 8),
    (4011, "cum_guild_tech2", 2), (4012, "cum_guild_tech2", 4),
    (4013, "cum_guild_tech3", 3), (4014, "cum_guild_tech4", 2),
    (4015, "cum_guild_tech5", 2), (4016, "cum_guild_tech6", 2),
    (4017, "cum_guild_tech7", 2),
    (4021, "cum_guild_exp", 1000000), (4022, "cum_guild_exp", 2000000),
    (4023, "cum_guild_exp", 3000000), (4024, "cum_guild_exp", 4000000),
    (4025, "cum_guild_exp", 5000000),
    (4026, "cum_guild_tech_exp", 1000000), (4027, "cum_guild_tech_exp", 2000000),
    (4028, "cum_guild_tech_exp", 3000000), (4029, "cum_guild_tech_exp", 4000000),
    (4030, "cum_guild_tech_exp", 5000000),
    (4031, "cum_guild_raid_best", 50000), (4032, "cum_guild_raid_best", 120000),
    (4033, "cum_guild_raid_best", 240000), (4034, "cum_guild_raid_best", 300000),
    (4035, "cum_guild_raid_best", 600000),
    (4036, "cum_guild_raid_battles", 10), (4037, "cum_guild_raid_battles", 30),
    (4038, "cum_guild_raid_battles", 150),
    (4039, "cum_guild_raid_total", 500000), (4040, "cum_guild_raid_total", 5000000),
    # —— 週間（exp=2，逐周重置）——
    (9210, "w_scraft", 100), (9211, "w_cook", 20), (9212, "w_qb", 100),
    (9213, "w_dgn", 60), (9214, "w_kill", 2000),
    (9220, "w_sup4", 10), (9221, "w_sup1", 60), (9222, "w_mishi_named", 50),
    (9223, "w_lvup", 50), (9240, "w_awaken", 20), (9241, "w_dailyquest", 15),
    # —— レイドの職人技（週間：当周单场最高）／討伐の達人（週間：当周累计）——
    (9250, "raid_best_week", 30000), (9251, "raid_best_week", 50000),
    (9252, "raid_best_week", 100000), (9253, "raid_best_week", 500000),
    (9254, "raid_best_week", 3000000), (9255, "raid_best_week", 6000000),
    (9256, "raid_best_week", 9000000), (9257, "raid_best_week", 12000000),
    (9260, "raid_total_week", 1000000), (9261, "raid_total_week", 2500000),
    (9262, "raid_total_week", 5000000), (9263, "raid_total_week", 15000000),
    (9264, "raid_total_week", 25000000), (9265, "raid_total_week", 35000000),
    (9266, "raid_total_week", 50000000), (9267, "raid_total_week", 100000000),
    # —— 累计 meta（週間/月間 tab 但语义是累计，不随期间重置）——
    (9242, "cum_daily_done", 100),  # 【日実績】100 回达成
    (9532, "cum_daily_done", 15),   # 毎日実績 15 回达成（新人訓練 32）
    (9320, "cum_mishi", 500),       # みっしぃ 500 匹
    (9322, "cum_weekly_done", 40),  # 【週実績】40 回达成
    # —— 月間（exp=3，逐月重置）——
    (9310, "m_awaken_fail", 10), (9311, "m_awaken", 30), (9312, "m_awaken", 60),
    (9313, "m_awaken3", 15), (9314, "m_awaken4", 10), (9315, "m_awaken5", 5),
    (9316, "m_awaken6", 2), (9321, "m_refine", 20),
    # —— 新人訓練 9504 起的补充段（能判定的全接上；其余管道）——
    # 9506 =「06 支援で 6キャラクターゲット」= **抽卡获得 6 个角色**
    # （2026-10-12 深夜9 实锤：标题文本 5009506；原映射 cum_support 写错——
    #  用户报"06抽卡获得角色不计数"；计数在 h_gacha 发放处 bump）
    # 9508 =「08 戦闘中にセラスの薬を使用」(2026-10-13 晚⑦ 文本实锤 5009508；
    #  用户报"战斗训练08要求吃一次复活药"）= 战斗里用复活药 1 回 → cum_revive
    #  （battle.on_player_use 尾部 achv.on_battle_item 计数；原来借 cum_medic
    #   会被任意药水蹭掉，已拆键）
    (9504, "cum_quartz", 3), (9506, "cum_gacha_roles", 6),
    (9507, "cum_power", 1200),
    (9508, "cum_revive", 1), (9511, "cum_scraft", 10), (9512, "cum_shop_quartz", 2),
    (9513, "cum_slot_open", 3), (9515, "cum_dispel", 3),
    (9516, "cum_gacha_mishi", 5), (9517, "cum_train_mishi", 5),
    (9519, "cum_power", 2000), (9520, "cum_move_continent", 1),
    (9521, "cum_cabin_make", 1), (9522, "cum_cabin_rank3", 3),
    (9523, "cum_cabin_remodel", 1), (9524, "cum_cabin_facility", 1),
    (9525, "cum_cooking", 1), (9526, "cum_quartz", 6),
    (9529, "cum_expedition", 1), (9531, "cum_event_dgn", 1),
    (9534, "cum_expedition", 6), (9536, "cum_power", 3200),
    (9537, "cum_recollect", 2), (9538, "cum_airship_income", 60000),
    (9543, "cum_gacha_named", 20), (9545, "cum_quartz", 10),
    (9546, "cum_arts", 30), (9548, "cum_awaken", 2), (9549, "rarity4", 2),
)
# 週間/月間 各自要随期间重置的成就 id 集（含レイド系统）
WEEKLY_ALL_IDS = (frozenset((9210, 9211, 9212, 9213, 9214, 9220, 9221, 9222,
                             9223, 9240, 9241))
                  | frozenset(range(9250, 9258)) | frozenset(range(9260, 9268)))
MONTHLY_ALL_IDS = frozenset(range(9310, 9317)) | frozenset((9321,))

# 新人訓練链里"特定 section 首通"目标：section -> 成就 id
# （9509 東ボース街道・中級－1 / 9535 上級－1 / 9539 巨石の砦・南区画・中級－3
#   / 9547 王都地下水路・東区画・中級－3；由 on_dungeon_clear 授予）
TUT_SECTION = {5001: 9509, 5003: 9535, 5015: 9539, 5024: 9547}

# 探索地区域成就表（servers/section_achv_map.json：成就id -> [section ids]，
# build 脚本 _incoming/_build_section_map.py）：全部列出 section 首通 → 授予。
# みっしぃ角色集合（servers/mishi_roles.json，role._modelInfo → model._name
# 含「みっしぃ」的 role id；9320/9516/9517 用）。
_SECTION_MAP = None
_MISHI = None
_CH_STARS = None


def _chapter_star_ids():
    """{章节包id: {星节点成就id…}}——training_events.json 的 _stageAchv 汇总。"""
    global _CH_STARS
    if _CH_STARS is None:
        _CH_STARS = {}
        try:
            with open(os.path.join(_HERE, "training_events.json"),
                      encoding="utf-8") as f:
                te = json.load(f)
            for row in te.values():
                grp = int(row.get("_chapterAchvGroup") or 0)
                stars = [int(x) for x in (row.get("_stageAchv") or []) if int(x or 0)]
                if grp and stars:
                    _CH_STARS.setdefault(grp, set()).update(stars)
        except (OSError, ValueError):
            pass
    return _CH_STARS


_MANUAL_REWARD_IDS = None


def _manual_reward_ids():
    """不能进「一键领取」的成就奖励（战斗训练左下角 訓練評価特別賞）。

    2026-11-01 用户第 4 条：这些奖励必须玩家在战斗训练面板逐个点击领取；
    旧实现 cmd20 RewardAll 会把所有未领奖励一起领掉，导致刚打完章节就
    自动显示"受取済み"。id = 章节训练评价组 ×100 + 1/2/3
    （见 _chapter_star_ids 的 base 计算）。
    """
    global _MANUAL_REWARD_IDS
    if _MANUAL_REWARD_IDS is None:
        _MANUAL_REWARD_IDS = set()
        try:
            for grp in _chapter_star_ids().keys():
                base = int(grp) * 100 + 1
                _MANUAL_REWARD_IDS.update((base, base + 1, base + 2))
        except Exception:
            pass
    return _MANUAL_REWARD_IDS


def _owned_rarity(conn):
    """已拥有角色按 _rarity 计数。"""
    try:
        import player_data as PD
        import design as D
        roles = D.table("role")
        out = {}
        for rid in PD.roles_owned(conn):
            r = int((roles.get(str(rid)) or {}).get("_rarity") or 0)
            out[r] = out.get(r, 0) + 1
        return out
    except Exception:
        return {}


def _today():
    # 服务器时区是 UTC；成就的日/周/月必须按 JST 06:00 换期。
    import server_time as _ST
    return _ST.day_key()


def _week_key():
    import server_time as _ST
    return _ST.week_key()                 # ISO 周，如 2026-W41


def _month_key():
    import server_time as _ST
    return _ST.month_key()


def _period(conn, kind):
    """通用期间计数状态（day/week/month）：{"<期间字段>": 键, "counts": {key: n}}。

    换期自动重置：把上一期该组的成就从 achieved / 已领里撤下、删通知，
    并排 Expired(4) 结果——客户端 ProcessJsonResult 的 Expired 分支会
    RemoveAchieved/RemoveHasReward，界面上退回未达成（下期可再拿）。
    week/month 还可能带 "raid" dict（レイド挑戦一覧用）。
    """
    if kind == "day":
        skey, fkey, ids, get_key = "achv_daily", "day", DAILY_ALL_IDS, _today
    elif kind == "week":
        skey, fkey, ids, get_key = "achv_weekly", "week", WEEKLY_ALL_IDS, _week_key
    else:
        skey, fkey, ids, get_key = "achv_monthly", "month", MONTHLY_ALL_IDS, _month_key
    now_key = get_key()
    d = conn.state.get(skey) or {}
    if d.get(fkey) == now_key:
        return d
    acc = conn.state.get("achievements") or {}
    expired = [aid for aid in sorted(ids) if str(aid) in acc]
    for aid in expired:
        acc.pop(str(aid), None)
        try:
            cl = conn.state.get("achv_rewarded") or []
            if aid in cl:
                cl.remove(aid)
        except ValueError:
            pass
        _remove_reward_notification(conn, aid)   # 通知也不该再挂着
    if expired:
        _queue(conn, [(4, aid, 0) for aid in expired])   # Expired
        _log("> [成就] %s成就换期重置：%s"
             % ({"day": "日间", "week": "週間", "month": "月間"}[kind], expired))
    d = {fkey: now_key, "counts": {}}
    conn.state[skey] = d
    return d


def _daily(conn):
    """日間计数状态（兼容包装：既有调用点不变）。"""
    return _period(conn, "day")


def on_daily(conn, key, n=1):
    """日间计数 +n，并让 sync_progress 检查全部日间成就（基础/中级/上级/meta）。

    可用的 key：d_explore / d_battle / d_char / d_prof / d_quartz / d_shop /
    d_ap / d_mira / d_role_get / d_material / d_raid(用 on_raid 更好) / …
    未实装系统的 key（d_support/d_named/d_airship/d_expedition/d_tournament/
    d_event_exp/d_quest/d_cooking/d_accessory/d_awaken）等对应玩法实装后
    在事件处调本函数即可生效。返回新授予的成就 id 列表。
    """
    try:
        d = _daily(conn)
        d["counts"][key] = int(d["counts"].get(key) or 0) + int(n)
        return sync_progress(conn)
    except Exception:
        return []


def on_raid(conn, single_damage):
    """レイドバトル 1 场结算钩子（三层计数一次更新）：

    * 日：当日总伤害 + 单场最高 → 9156-58（当日总）/ 9170-77（当日单场）
    * 週：当周总/单场最高 → 9250-57（单场）/ 9260-67（总）
    * 永久：总伤害/场数/单场最高 → 3491-3500
    同时给 9139 参与次数 +1。⚠️ 离线版没有レイド玩法——实装后在结算处
    调 `achv.on_raid(conn, 本场伤害)` 即生效（9170-77 列表条目本身还要
    quest 204 完成才显示：design 门闩 trigger 3611，客户端 IsTriggerPass）。
    """
    try:
        dmg = int(single_damage or 0)
        if dmg <= 0:
            return []
        d = _period(conn, "day")
        rd = d.setdefault("raid", {})
        rd["total"] = int(rd.get("total") or 0) + dmg
        rd["best"] = max(int(rd.get("best") or 0), dmg)
        counts = d["counts"]
        counts["d_raid"] = int(counts.get("d_raid") or 0) + 1
        wk = _period(conn, "week")
        wr = wk.setdefault("raid", {})
        wr["total"] = int(wr.get("total") or 0) + dmg
        wr["best"] = max(int(wr.get("best") or 0), dmg)
        ra = conn.state.setdefault("raid_all", {})
        ra["total"] = int(ra.get("total") or 0) + dmg
        ra["battles"] = int(ra.get("battles") or 0) + 1
        ra["best"] = max(int(ra.get("best") or 0), dmg)
        return sync_progress(conn)
    except Exception:
        return []


_ROLE_STATS = None


def _role_stats():
    """servers/role_stats.json：role -> 基础属性+成长（_build_role_stats.py 导出）。"""
    global _ROLE_STATS
    if _ROLE_STATS is None:
        try:
            with open(os.path.join(_HERE, "role_stats.json"), encoding="utf-8") as f:
                _ROLE_STATS = json.load(f)
        except (OSError, ValueError):
            _ROLE_STATS = {}
    return _ROLE_STATS


def _role_lv(conn, rid):
    """角色的等级（按实例 uid 记账；缺省 1）。

    2026-11-01：旧实现对 `role-local-<rid>#<serial>`（抽卡首只/複製体）
    全部查不到 → 战斗按 Lv1 算成长。改走 rewards.role_level，与角色面板/
    伤害公式同一口径；uid 缺省时它会取编成中选中的实例。
    """
    try:
        import rewards as _R
        return int(_R.role_level(conn, int(rid))[0])
    except Exception:
        pass
    rl = conn.state.get("role_lv") or {}
    for k in ("role-local-%s" % rid, str(rid)):
        v = rl.get(k)
        if isinstance(v, dict) and v.get("lv"):
            return int(v["lv"])
    for k, v in rl.items():
        if str(k).startswith("role-local-%s#" % rid) \
                and isinstance(v, dict) and v.get("lv"):
            return int(v["lv"])
    return 1


def _team_power(conn):
    """队伍总战力（戦闘力）——9507/9519/9536「チーム総戦力 1200/2000/3200P」。

    公式（README ③²²，用户截图校准）= RoleUtil.GetTeamScore(L343314)：
        单体分 = floor((HP*4 + STR*10 + ATS*10 + DEF*5 + ADF*5) * SPD / 200)
        队伍   = 最高单体分 + floor(其余之和 × 0.1)
    属性 = 设计行基础 + 成长率×(等级-1)（role_stats.json + role_lv）。
    ⚠️ 装备/回路/覚醒等加成的"最终属性重建"尚未复刻——本值是**下界**
    （实测下界也为门槛的数十倍：62112 单卡 ≈8.9 万，门槛 1200/2000/3200），
    判定这三个成就足够；日后需要精确显示再补重建链。
    """
    try:
        import player_data as PD
        roles = [int(r) for r in PD.deploy_ids(conn)]
    except Exception:
        return 0
    stats = _role_stats()
    scores = []
    for rid in roles:
        s = stats.get(str(rid))
        if not s:
            continue
        lv = max(1, _role_lv(conn, rid))
        n = lv - 1

        def g(base):
            return float(s.get(base) or 0) + float(s.get(base + "r") or 0) * n
        hp, st, ats = g("hp"), g("str"), g("ats")
        de, adf, spd = g("def"), g("adf"), g("spd")
        if spd <= 0:
            continue
        score = int((hp * 4 + st * 10 + ats * 10 + de * 5 + adf * 5)
                    * spd / 200.0)
        scores.append(max(0, score))
    if not scores:
        return 0
    top = max(scores)
    return top + int(sum(scores) - top) // 10


def progress_map(conn):
    """{achv_id: (current, need)}——服务器可判定的成就进度（现算）。"""
    prog = {}
    n = int(conn.state.get("train_count") or 0)
    for aid, need in TRAIN_COUNT_ACHVS:
        prog[aid] = (n, need)
    for aid, need in PROF_TRAIN_TIERS:
        prog[aid] = (n, need)
    n_char = int(conn.state.get("char_train_count") or 0)
    for aid, need in CHAR_TRAIN_TIERS:
        prog[aid] = (n_char, need)
    n_qb = int(conn.state.get("qb_clear_count") or 0)
    for aid, need in QB_CLEAR_TIERS:
        prog[aid] = (n_qb, need)
    rc = _owned_rarity(conn)
    for aid, star, need in RARITY_ACHVS:
        prog[aid] = (rc.get(star, 0), need)
    acc = set(int(k) for k in (conn.state.get("achievements") or {})
              if str(k).isdigit())
    # ★ 2026-10-19（用户实报：困难和噩梦全通关但左下角宝箱进度不到 100%）
    #   每组的三个宝箱成就门槛**不同**（achv_meta.json 的 check_counts，
    #   来自 design achievement._checkCount）：普通 45/82/90，困难
    #   18/27/30（第一章 19/29/33），噩梦 19/26/30（第一章 21/29/33）…
    #   旧实现写死 45/82/90 → 困难/噩梦 cnt 最多 30/33，永远到不了 100%，
    #   奖励成就也永远不授予。改成按成就自己的 checkCount。
    _chk = _load_meta().get("check_counts") or {}
    for grp, stars in _chapter_star_ids().items():
        base = grp * 100 + 1
        cnt = len([i for i in stars if i in acc])
        for off, fallback in ((0, 45), (1, 82), (2, 90)):
            aid = base + off
            need = int(_chk.get(str(aid)) or fallback)
            prog[aid] = (cnt, need)
    # 日間（基础12 / 中级10 / 上级5 / レイド系 / 三个 meta，计数逐日重置）
    try:
        d = _daily(conn)
        counts = d.get("counts") or {}

        def _daily_done(pairs):
            return len([1 for aid2, k2, need2 in pairs
                        if int(counts.get(k2) or 0) >= need2])

        for group in (DAILY_ACHVS, DAILY_MID_ACHVS, DAILY_UP_ACHVS):
            for aid, k, need in group:
                prog[aid] = (int(counts.get(k) or 0), need)
        rd = d.get("raid") or {}
        for aid, need in DAILY_RAID_TOTAL_TIERS:
            prog[aid] = (int(rd.get("total") or 0), need)
        for aid, need in RAID_SINGLE_TIERS:
            prog[aid] = (int(rd.get("best") or 0), need)
        done_basic = _daily_done(DAILY_ACHVS)
        done_mid = _daily_done(DAILY_MID_ACHVS)
        done_up = _daily_done(DAILY_UP_ACHVS)
        prog[9122] = (done_basic, 10)                 # 本日の日課
        prog[9140] = (done_mid, 8)                    # 中級挑戦
        prog[9160] = (done_basic + done_mid + done_up, 28)  # 遊撃士の本職
    except Exception:
        pass
    # —— 全表挂钩批次（TIER_ACHVS；週間/月間/永久累计/特殊键现算）——
    try:
        cum = conn.state.get("achv_cum") or {}
        wcounts = _period(conn, "week").get("counts") or {}
        mcounts = _period(conn, "month").get("counts") or {}
        wraid = (_period(conn, "week").get("raid") or {})
        rall = conn.state.get("raid_all") or {}
        cleared = conn.state.get("dgn_cleared") or []
        members = None
        rarity = None
        for aid, key, need in TIER_ACHVS:
            if key == "members":
                if members is None:
                    try:
                        import player_data as PD
                        members = len(PD.roles_owned(conn))
                    except Exception:
                        members = 0
                cur = members
            elif key in ("rarity4", "rarity5", "rarity6"):
                if rarity is None:
                    rarity = _owned_rarity(conn)
                cur = rarity.get(int(key[-1]), 0)
            elif key == "dgn_first":
                cur = len(cleared)
            elif key == "raid_best_all":
                cur = int(rall.get("best") or 0)
            elif key == "raid_total_all":
                cur = int(rall.get("total") or 0)
            elif key == "raid_battles_all":
                cur = int(rall.get("battles") or 0)
            elif key == "raid_best_week":
                cur = int(wraid.get("best") or 0)
            elif key == "raid_total_week":
                cur = int(wraid.get("total") or 0)
            elif key.startswith("w_"):
                cur = int(wcounts.get(key) or 0)
            elif key.startswith("m_"):
                cur = int(mcounts.get(key) or 0)
            elif key == "cum_power":
                cur = _team_power(conn)
            else:
                cur = int(cum.get(key) or 0)
            prog[aid] = (cur, need)
    except Exception:
        pass
    return prog


def sync_progress(conn, silent=False):
    """按可判定进度补授成就（数量够了就发）+ 排百分比刷新。返回新授予 id。

    最多循环 3 轮：授予本身会推进 meta 计数（如日/週実績授予 → cum_daily_done
    +1 → 9242/9532/9322 meta 达成），一轮内授完的还没算进下一轮。
    """
    added = []
    for _ in range(3):
        got = grant(conn, [aid for aid, (cur, need) in progress_map(conn).items()
                           if need and cur >= need], silent=silent)
        added.extend(got)
        if not got:
            break
    if not silent:
        sync_percent(conn)
    return added


def _queue(conn, results):
    """(type, id, v1) 结果入待播队列（客户端 Poll(18) 取走）。"""
    pend = conn.state.setdefault("achv_pending", [])
    for t, i, v1 in results:
        pend.append({"t": int(t), "id": int(i), "v1": int(v1)})


def sync_percent(conn):
    """把 progress_map 里**变化过**的进度排成 PercentageChanged(3) 结果。

    客户端 ProcessJsonResult 的 PercentageChanged 分支 -> UpdatePercentage，
    実績页 / 新人訓練面板 / 训练面板的评价星级条都会当场刷新。
    原来只有登录时的 InitData 带进度（而且 flag 没带 HasPercentage=8 位、
    被客户端整个跳过——用户报"训练特别评价赏还是 0%"）。
    快照存在 conn.state["achv_pct_snapshot"]，重复值不再发。
    """
    try:
        prog = progress_map(conn)
        acc = conn.state.get("achievements") or {}
        snap = conn.state.setdefault("achv_pct_snapshot", {})
        results = []
        for aid, (cur, need) in prog.items():
            if not need or need <= 0:
                continue
            per = 100 if str(aid) in acc else min(99, max(0, cur) * 100 // need)
            key = str(aid)
            if snap.get(key) != per:
                snap[key] = per
                results.append((3, aid, per))     # 3 = PercentageChanged
        if results:
            _queue(conn, results)
    except Exception:
        pass


def on_train(conn):
    """熟練度訓練成功 1 回：訓練计数 + 日间计数 + 进度补授/刷新。"""
    conn.state["train_count"] = int(conn.state.get("train_count") or 0) + 1
    conn.state["char_train_count"] = int(conn.state.get("char_train_count") or 0) + 1
    try:
        counts = _daily(conn)["counts"]
        counts["d_prof"] = int(counts.get("d_prof") or 0) + 1
        counts["d_char"] = int(counts.get("d_char") or 0) + 1
    except Exception:
        pass
    return sync_progress(conn)


def on_battle_clear(conn):
    """战斗训练通关 1 次（戦闘訓練 3471 系 + 日间 9111）。"""
    conn.state["qb_clear_count"] = int(conn.state.get("qb_clear_count") or 0) + 1
    try:
        counts = _daily(conn)["counts"]
        counts["d_battle"] = int(counts.get("d_battle") or 0) + 1
    except Exception:
        pass
    return sync_progress(conn)


# ---------------------------------------------------------------------------
# 全表挂钩批次的事件入口（2026-10-11 晚）
# ---------------------------------------------------------------------------

def _section_map():
    """section_achv_map.json：区域成就 id -> 需全部首通的 section 列表。"""
    global _SECTION_MAP
    if _SECTION_MAP is None:
        try:
            with open(os.path.join(_HERE, "section_achv_map.json"),
                      encoding="utf-8") as f:
                _SECTION_MAP = {int(k): [int(x) for x in v]
                                for k, v in json.load(f).items()}
        except (OSError, ValueError):
            _SECTION_MAP = {}
    return _SECTION_MAP


def _mishi_roles():
    """みっしぃ系角色 id 集合（mishi_roles.json）。"""
    global _MISHI
    if _MISHI is None:
        try:
            with open(os.path.join(_HERE, "mishi_roles.json"),
                      encoding="utf-8") as f:
                _MISHI = frozenset(int(x) for x in json.load(f))
        except (OSError, ValueError):
            _MISHI = frozenset()
    return _MISHI


def bump(conn, key, n=1):
    """永久累计计数 +n（未实装系统的管道：事件点调它即自动接入成就）。"""
    try:
        c = conn.state.setdefault("achv_cum", {})
        c[key] = int(c.get(key) or 0) + int(n)
        return sync_progress(conn)
    except Exception:
        return []


def on_scraft(conn):
    """战斗里放一次 S技（battle.on_sbreak，108 SBreak）：9511(10回) + 週間 9210(100回)。"""
    added = []
    try:
        c = conn.state.setdefault("achv_cum", {})
        c["cum_scraft"] = int(c.get("cum_scraft") or 0) + 1
        wk = _period(conn, "week")["counts"]
        wk["w_scraft"] = int(wk.get("w_scraft") or 0) + 1
        added = sync_progress(conn)
    except Exception:
        pass
    return added


def on_arts(conn):
    """战斗里放一次アーツ（battle.on_player_spell）：9546 アーツ使用 30 回。"""
    return bump(conn, "cum_arts")


def on_dispel(conn):
    """③⁶¹ 驱动解除一次（妨害石英打断驱动中的咏唱，battle.on_player_attack）。

    → 新人訓練 9515「15 敵が駆動中の技とアーツを3回解除」计数 cum_dispel×3。
    """
    return bump(conn, "cum_dispel")


def on_kills(conn, n):
    """击倒敌人 n 只（battle.on_player_attack 的 dead_now）：週間 9214(2000体)。"""
    try:
        n = int(n or 0)
        if n <= 0:
            return []
        wk = _period(conn, "week")["counts"]
        wk["w_kill"] = int(wk.get("w_kill") or 0) + n
        return sync_progress(conn)
    except Exception:
        return []


def on_battle_item(conn, kind=""):
    """战斗里用消耗品（battle.on_player_use 尾部；kind=item_battle.json 的效果类）。

    * kind == "revive"（復活/蘇生薬，セラスの薬 30007 / ゼラムパウダー 30009…）
      → 9508「08 戦闘中にセラスの薬を使用」计数 cum_revive +1
      （2026-10-13 晚⑦：用户报"战斗训练08要求吃一次复活药"——以前复活药本身
        不工作、也没有任何计数点）。同时计入 cum_medic（见下）。
    * kind in ("revive", "hp", "hp_pct")：医薬品使用 → cum_medic +1
      （3441【隠し1】模範的メディック 20 回；原来只铺管道没有事件点）。
    """
    added = []
    try:
        c = conn.state.setdefault("achv_cum", {})
        if kind == "revive":
            c["cum_revive"] = int(c.get("cum_revive") or 0) + 1
        if kind in ("revive", "hp", "hp_pct"):
            c["cum_medic"] = int(c.get("cum_medic") or 0) + 1
        added = sync_progress(conn)
    except Exception:
        pass
    return added


def heal_named(conn):
    """老档自愈：9543（指名召集 20名）已达成但 cum_gacha_named 没记账。

    2026-10-27 用户第 2 条：旧版 h_role_shop 只记みっしぃ，不记
    cum_gacha_named；用户已要請 21 名，9543 由 GM 补授。这里按
    9543 已达成把计数补到 20（只增不减），后续要請继续从 20 累加。
    """
    try:
        c = conn.state.setdefault("achv_cum", {})
        if int(c.get("cum_gacha_named") or 0) >= 20:
            return 0
        if "9543" not in (conn.state.get("achievements") or {}):
            return 0
        old = int(c.get("cum_gacha_named") or 0)
        c["cum_gacha_named"] = 20
        _log("> [成就] 老档自愈：9543 已达成 → cum_gacha_named=20")
        return 20 - old
    except Exception:
        pass
    return 0


def heal_awaken(conn):
    """老档自愈：已有覚醒变身但 cum_awaken 从未记账 → 补计量。

    2026-10-27 用户第 2 条：新人訓練 48「キャラクター覚醒をする」不动。
    旧版 rewards.advance_role 成功时没有 cum_awaken 事件点，老档里
    role_uid_override 已记录多只覚醒后的新形态。这里以
    role_advance.json 的 next / special_next 为目标集合，统计角色覆写里
    命中的条数（只增不减；衣装着替的 target 一般不在觉醒目标表里）。
    """
    try:
        c = conn.state.setdefault("achv_cum", {})
        if int(c.get("cum_awaken") or 0) >= 2:
            return 0
        ov = conn.state.get("role_uid_override") or {}
        if not ov:
            return 0
        try:
            with open(os.path.join(_HERE, "role_advance.json"),
                      encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return 0
        targets = set()
        for rid, row in (d.get("roles") or {}).items():
            nxt = int(row.get("next") or 0)
            sp = int(row.get("special_next") or 0)
            if nxt:
                targets.add(nxt)
            if sp and sp != int(rid):
                targets.add(sp)
        done = 0
        for key in ov:
            try:
                if int(key) in targets:
                    done += 1
            except (TypeError, ValueError):
                continue
        old = int(c.get("cum_awaken") or 0)
        if done > old:
            c["cum_awaken"] = done
            _log("> [成就] 老档自愈：已有覚醒 %d 只 → cum_awaken=%d（9548）"
                 % (done, done))
            return done - old
    except Exception:
        pass
    return 0


def heal_recollect(conn):
    """老档自愈：已完成回想战斗（42101-42121）但 cum_recollect 从未记账。

    2026-10-27 用户第 3 条：新人訓練 37「戦闘訓練回想バトル 2回挑戦」不动。
    存档里 42101/42102/42103 已完成（status=4），但旧版没有 cum_recollect
    事件点。登录时按已完成任务数补一次（只增不减；重打仍由 training
    after_battle 继续 +1）。
    """
    try:
        c = conn.state.setdefault("achv_cum", {})
        done = 0
        qs = conn.state.get("quests") or {}
        for qid in range(42101, 42122):
            q = qs.get(str(qid)) or {}
            if int(q.get("status") or 0) == 4:
                done += 1
        old = int(c.get("cum_recollect") or 0)
        if done > old:
            c["cum_recollect"] = done
            _log("> [成就] 老档自愈：已完成回想 %d 场 → cum_recollect=%d（9537）"
                 % (done, done))
            return done - old
    except Exception:
        pass
    return 0


def heal_event_dgn(conn):
    """老档自愈：已经通关过事件探索地，但 cum_event_dgn 从未记过账。

    2026-10-27 用户第 8 条：9531 之前没有事件点，用户已经打过活动副本
    （存档 dgn_cleared 里有 2003/2012/2016/2021 等），升级后应当直接
    显示 100%，不能要求再打一局。登录时扫一次已通关 section 即可。
    """
    try:
        c = conn.state.setdefault("achv_cum", {})
        if int(c.get("cum_event_dgn") or 0) > 0:
            return 0
        cleared = []
        for x in (conn.state.get("dgn_cleared") or []):
            try:
                cleared.append(int(x))
            except (TypeError, ValueError):
                continue
        if not cleared:
            return 0
        import event_dungeon as _ED
        for sec in cleared:
            for inst in list(range(101, 108)) + list(range(124, 131)):
                if sec in _ED.sections_of(inst):
                    c["cum_event_dgn"] = 1
                    _log("> [成就] 老档自愈：已通关事件探索地 section %s → "
                         "cum_event_dgn=1（9531）" % sec)
                    return 1
    except Exception:
        pass
    return 0


def on_dungeon_clear(conn, instance=0, section=0):
    """探索地摸球通关一次。

    * 週間 9213「探索地探索 60 回」（含重复通关）
    * 首通（section 第一次清）：3201 系（dgn_first 现算）、新人訓練的
      特定 section 目标（TUT_SECTION）、区域成就（section_achv_map：
      该成就列出的 section **全部**首通才授予）
    """
    added = []
    try:
        sid = int(section or 0)
        cleared = conn.state.setdefault("dgn_cleared", [])
        first = bool(sid) and sid not in cleared
        if first:
            cleared.append(sid)
        wk = _period(conn, "week")["counts"]
        wk["w_dgn"] = int(wk.get("w_dgn") or 0) + 1
        ids = []
        if first:
            t = TUT_SECTION.get(sid)
            if t:
                ids.append(t)
            for aid, secs in _section_map().items():
                if sid in secs and all(s in cleared for s in secs):
                    ids.append(aid)
        # 2026-10-27 用户第 8 条：新人訓練 31「イベント探索地をクリア」
        # （9531 / cum_event_dgn）。此前全服务器没有这个计数的事件点 →
        # 事件探索地通关后面板仍显示 0%。事件副本（含日版本 124-130）通关
        # 就 +1；普通探索地不算。
        try:
            import event_dungeon as _ED8
            if _ED8.is_event_instance(instance):
                c8 = conn.state.setdefault("achv_cum", {})
                c8["cum_event_dgn"] = int(c8.get("cum_event_dgn") or 0) + 1
                ids.append(9531)
        except Exception:
            pass
        got = grant(conn, ids)
        got += sync_progress(conn)
        if got:
            _log("> [成就] 探索地通关 section %s（首通=%s）→ 授予 %s"
                 % (sid, first, got))
        added = got
    except Exception:
        pass
    return added


def on_training_clear(conn, row=None):
    """战斗训练通关的补充钩子（training.after_battle 在 on_battle_clear 后调）：

    * 週間 9212「戦闘訓練 100 回」（当周次数）
    * 9528 / 9542：序章 -HARD- バトル 3 / バトル 10（_difficulty=1 + _sort）
    """
    added = []
    try:
        wk = _period(conn, "week")["counts"]
        wk["w_qb"] = int(wk.get("w_qb") or 0) + 1
        ids = []
        r = row or {}
        if int(r.get("_difficulty") or 0) == 1 and r.get("_chapter") in (None, 0):
            s = int(r.get("_sort") or 0)
            if s == 3:
                ids.append(9528)
            elif s == 10:
                ids.append(9542)
        got = grant(conn, ids)
        got += sync_progress(conn)
        added = got
    except Exception:
        pass
    return added


def on_role_levelup(conn, rid=0, ups=0, new_lv=0):
    """角色升级（rewards.add_role_exp 尾部）：週間 9223(50回) + 9533 角色 Lv30。"""
    added = []
    try:
        ups = int(ups or 0)
        if ups > 0:
            wk = _period(conn, "week")["counts"]
            wk["w_lvup"] = int(wk.get("w_lvup") or 0) + ups
        ids = []
        if int(new_lv or 0) >= 30:
            ids.append(9533)
        got = grant(conn, ids)
        got += sync_progress(conn)
        added = got
    except Exception:
        pass
    return added


def on_role_get(conn, role_id=0):
    """获得角色（player_data.grant_role 尾部）。

    * みっしぃ 获得数 +1（9320 みっしぃ 500 匹）
    * 进度刷新：3091-3097 成员数 / 3077-3088 ★5★6 / 9549 ★4 2名
      （这些不靠计数，progress_map 现算——新角色入账后这里推一把）
    """
    added = []
    try:
        if int(role_id or 0) in _mishi_roles():
            c = conn.state.setdefault("achv_cum", {})
            c["cum_mishi"] = int(c.get("cum_mishi") or 0) + 1
        added = sync_progress(conn)
    except Exception:
        pass
    return added


def on_train_use_mishi(conn, n=1):
    """熟練度訓練消耗了みっしぃ素材（rewards.train_role）：9517(5回)。"""
    return bump(conn, "cum_train_mishi", n)


def on_move_continent(conn):
    """大陸移動（踏入リベル map 100）：9520「20 大陸移動 リーベル」。

    ③⁷⁷d（2026-10-16 用户实报"按20的说明移动到利贝尔、未完成"）：该计数
    原全库无钩子。挂点：h_exploration 的 SwitchCity(48)/UpdateLocation(96)/
    SwitchMap(112)（客户端上报进入 map 100 = リベル）+ design.py 的
    `_send_to_grancel_airport`（201 出航送王都 = 剧情版大陸移動）。
    """
    return bump(conn, "cum_move_continent")


def _remove_reward_notification(conn, aid):
    """领取后把该成就的「報酬が受取可能です」通知移出列表（官方行为：领了就消）。

    变更(Remove) 随客户端下次 poll 下发 → 通知面板条目即时消失。"""
    try:
        nid = (_load_meta().get("notifications") or {}).get(str(int(aid)))
    except (TypeError, ValueError):
        return
    if not nid:
        return
    try:
        import notifications as NF
        NF.remove(conn, nid)
    except Exception:
        pass


def ensure_reward_notifications(conn):
    """给"已达成、没领、带通知文案"的成就补通知列表条目（老存档自愈；幂等）。

    （覆盖 achv.grant 之前授予过的成就——那时还没有通知链路。
    反向：已领取的成就通知应已消失，多余的清掉。）返回补了几条。
    """
    acc = conn.state.get("achievements") or {}
    claimed = set(_claimed(conn))
    notifs = _load_meta().get("notifications") or {}
    try:
        import notifications as NF
    except Exception:
        return 0
    n = 0
    for k in acc:
        try:
            i = int(k)
        except (TypeError, ValueError):
            continue
        if i in claimed or not has_reward(i):
            continue
        nid = notifs.get(str(i))
        if nid and not NF.has(conn, nid):
            NF.add(conn, nid)
            n += 1
    for i in claimed:                      # 已领的：通知不该还挂着
        nid = notifs.get(str(i))
        if nid and NF.has(conn, nid):
            NF.remove(conn, nid)
    return n


def _claimed(conn):
    return conn.state.setdefault("achv_rewarded", [])


def claim(conn, aid):
    """服务器侧领取（GM/调试用；= 客户端 Reward(19) 的语义，无回包）。

    返回是否真的领了（重复领返回 False）。"""
    try:
        aid = int(aid or 0)
    except (TypeError, ValueError):
        return False
    cl = _claimed(conn)
    if not aid or aid in cl:
        return False
    _grant_reward(conn, aid)
    cl.append(aid)
    _remove_reward_notification(conn, aid)
    _persist(conn)
    _log("> [成就] 领取奖励：%s（服务器侧）" % aid)
    return True


def _unclaimed_reward_ids(conn):
    """已达成、有奖励、还没领的成就 id（InitData 的 reward 列表）。"""
    acc = conn.state.get("achievements") or {}
    claimed = set(_claimed(conn))
    return [int(k) for k in acc if has_reward(k) and int(k) not in claimed]


def _init_data(conn):
    """InitData(33) 的完整字典（未序列化）。见 push_init 的分包说明。"""
    acc = conn.state.get("achievements") or {}
    reward = _unclaimed_reward_ids(conn)
    # ⚠️ flag 必须带 HasPercentage=8 —— 客户端 ProcessInitData 是**逐位门控**：
    #    HasInitDataFlag(obj.flag, InitDataFlag.HasPercentage) 不过就整段
    #    跳过 percentage 列表（反编译 310118）。之前只发 2|4 → 我们精心算的
    #    达成率全被丢弃 = 用户报"训练特别评价赏还是 0%"。
    # ★ 2026-10-20：必须带 HasPoint=1，否则客户端 ProcessJsonInitData 根本
    #   不更新 _point（反编译 310097）→ 手账右上角奖杯分数永远 0。
    flag = 1 | 2 | 8                          # HasPoint | HasAchieved | HasPercentage
    if reward:
        flag |= 4                             # HasReward
    # percentage：已达成=100%；未达成但服务器能数进度的（训练回数/稀有度拥有数/
    # 章节训练评价）给 current/need×100——客户端実績页/新人訓練面板的「達成率」
    # 都读这里（2026-10-11 用户报三类进度全为 0%）。
    percentage = [{"id": int(k), "per": 100} for k in acc]
    acked = set(int(k) for k in acc)
    try:
        for aid, (cur, need) in progress_map(conn).items():
            if aid in acked or not need or cur <= 0:
                continue
            per = min(99, cur * 100 // need)
            if per > 0:
                percentage.append({"id": aid, "per": per})
    except Exception:
        pass
    return {
        "flag": flag,
        "point": total_point(conn),
        "achieved": [{"id": int(k), "time": int(v)} for k, v in acc.items()],
        "reward": reward,
        "percentage": percentage,
        "expiration": [],
    }


def init_json(conn):
    return json.dumps(_init_data(conn), ensure_ascii=False,
                      separators=(",", ":"))


def _split_items(items, limit=45000):
    """按 UTF-8 字节数把列表切块（单帧 16 位长度域上限 65535）。"""
    chunks, cur, size = [], [], 0
    for it in items or []:
        n = len(json.dumps(it, ensure_ascii=False,
                           separators=(",", ":")).encode("utf-8")) + 1
        if cur and size + n > limit:
            chunks.append(cur)
            cur = []
            size = 0
        cur.append(it)
        size += n
    if cur:
        chunks.append(cur)
    return chunks


def push_init(conn, uid):
    """InitData 回复：大列表分多包，带 InitDataFlag.More=0x20。

    2026-10-24 实机：achieved+percentage 到 65739 字节，超过 Titan 的
    16 位帧长 → 服务器 ValueError、客户端 `PlayerAchievement still in
    syncing` 卡登录（用户报"新增卡池后进不去游戏"）。
    客户端 ProcessJsonInitData 逐包累加，只有最后一包不带 More 才置
    `_isInitDataLoaded`（反编译 310084/310132）。这里把 achieved /
    percentage 各自按 <=45000 字节切包；第一包带 point/reward。
    """
    d = _init_data(conn)
    packets = []
    for c in _split_items(d.get("achieved")):
        packets.append({"flag": 2, "achieved": c})       # HasAchieved
    for c in _split_items(d.get("percentage")):
        packets.append({"flag": 8, "percentage": c})      # HasPercentage
    if not packets:
        packets.append({"flag": 0})
    packets[0]["flag"] |= 1                               # HasPoint
    packets[0]["point"] = d.get("point", 0)
    if d.get("reward"):
        packets[0]["flag"] |= 4                           # HasReward
        packets[0]["reward"] = d["reward"]
    for i, p in enumerate(packets):
        obj = {
            "flag": int(p["flag"]) | (0x20 if i < len(packets) - 1 else 0),
            "point": int(p.get("point") or 0),
            "achieved": p.get("achieved") or [],
            "reward": p.get("reward") or [],
            "percentage": p.get("percentage") or [],
            "expiration": [],
        }
        _reply(conn, 33, uid, 0,
               json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def _reply(conn, cmd, uid, errno, payload=""):
    import rpc_ids as R
    conn.push(R.C_ACHIEVEMENT, uint32=[[cmd], [errno]], uint64=[[uid]],
              strings=[[payload]])


def handle(conn, u32, u64, s32, strs):
    """S_ACHIEVEMENT 分发（handlers.h_achievement 调）。"""
    cmd = u32[0][0] if u32 and u32[0] else 0
    uid = u64[0][0] if u64 and u64[0] else 0
    args = u32[1] if len(u32) > 1 else []

    if cmd == 17:                        # InitData
        push_init(conn, uid)

    elif cmd == 18:                      # Poll：有结果回 34，否则 35
        pend = conn.state.get("achv_pending") or []
        if pend:
            conn.state["achv_pending"] = []
            payload = json.dumps(
                [{"type": int(p.get("t", 1) if isinstance(p, dict) else 1),
                  "data": {"id": int(p.get("id") if isinstance(p, dict) else p),
                           "v1": int(p.get("v1") or 0) if isinstance(p, dict) else 0,
                           # PointIncreased(2) 需要 v2=新总分（旧实现只发 v1，
                           # 客户端 UpdatePoint 永远拿不到新值）。
                           "v2": int(p.get("v2") or 0) if isinstance(p, dict) else 0}}
                 for p in pend], ensure_ascii=False, separators=(",", ":"))
            _reply(conn, 34, uid, 0, payload)
        else:
            _reply(conn, 35, uid, 0)

    elif cmd == 19:                      # Reward [achvID]：回裸整数（原样回显）
        aid = int(args[0]) if args else 0
        cl = _claimed(conn)
        # ★ 2026-10-30 安全审计：必须校验「已达成 + 确实有奖励 + 未领」。
        #   旧实现只要 aid 不在已领列表就发奖 —— 改包遍历 achievement id
        #   可以领走全部奖励（BC/米拉/物品/角色）。
        acc = conn.state.get("achievements") or {}
        if aid and aid not in cl and (
                not SC.ONLINE_RULES or (str(aid) in acc and has_reward(aid))):
            _grant_reward(conn, aid)     # 真的发奖励（BC/米拉/耀晶片/体力）
            cl.append(aid)
            _remove_reward_notification(conn, aid)   # 领了 → 通知消失
            _persist(conn)
            _log("> [成就] 领取奖励：%s" % aid)
        elif SC.ONLINE_RULES and aid and aid not in cl:
            _log("! [安全] 成就 %s 领奖被拒（未达成或无奖励）" % aid)
        _reply(conn, 36, uid, 0, str(aid))

    elif cmd == 20:                      # RewardAll：把能领的都领掉
        # ★ 2026-11-01 用户第 4 条：战斗训练左下角「訓練評価特別賞」必须
        #   手动点击领取，不能随一键领取被顺手领走。这里跳过这些 id；
        #   InitData 的 reward 列表仍包含它们（客户端显示"可领取"），
        #   单条 Reward(19) 照常可领。
        manual = _manual_reward_ids()
        done = []
        skipped = []
        for aid in _unclaimed_reward_ids(conn):
            if int(aid) in manual:
                skipped.append(int(aid))
                continue
            _grant_reward(conn, aid)
            _claimed(conn).append(aid)
            _remove_reward_notification(conn, aid)
            done.append(aid)
        if done:
            _persist(conn)
            _log("> [成就] 一键领取：%s" % done)
        if skipped:
            _log("· [成就] 一键领取跳过训练评价特别賞（需手动）：%s"
                 % skipped)
        _reply(conn, 37, uid, 0, json.dumps({"all_success": 1, "list": done},
                                            ensure_ascii=False,
                                            separators=(",", ":")))

    elif cmd == 21:                      # RoleExchangeData（同步里发的，空列表）
        _reply(conn, 38, uid, 0, "[]")
