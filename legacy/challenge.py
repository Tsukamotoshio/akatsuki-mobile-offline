# -*- coding: utf-8 -*-
"""レイドバトル（客户端 Challenge 系统）——每日 3 次免费 + BC 追加，伤害排行榜。

链路（raid-scout 2026-10-17 实锤）：
  272 sync → 784（**恰 8 int + 1 str**：[rank, highScore, battleCnt(=剩余免费),
  rewardsGot, totalDamage, cashCount, resetCount(负秒), guildTotal] + challengeKey）；
  随 272 还要推排行榜（客户端没有单独的榜请求）：787 好友榜 / 788 总榜 / 789 公会榜。
  528 fight [0=免费/1=BC] → 服务端推 StartBattle(battle type=2 Challenge) → 真打一场
  （战斗中每笔伤害推 C_BATTLE TotalDamage=227）→ 结算后推 C_CHALLENGE 786
  （奖励 JSON 列表）→ 客户端重开 panel_challenge。
  529 reward_get → 785（2 int + 2 str：[worldTotalDamage, prevGuildTotal] +
  个人奖励 JSON + 公会奖励 JSON）。

③⁷⁹e（2026-10-17 用户）：周期化结算。
  * ★ 2026-10-19 恢复**官服每日 6:00**（swiki；此前 CYCLE_SECONDS=600 是
    测试设定，用户实报"打死怪物以后右上角的分数显示 0"——10 分钟一到
    total/best 全清零）。
  * 周期边界（JST 06:00）：世界BOSS 回满 1000 万；シェア/ギルド两条进度条
    清零（total / guild_total）、ベストレコード清零。
  * 重置瞬间按**上一周期成绩**结算 share/guild 档位，存 challenge.pending；
    玩家在重置后点一次 529 = 把所有已结算周期合并成一包领取。
  * 未到重置点时没有 pending → 529 返回空（只能靠战斗拿 786 参加賞）。
  * 784 的 rewardsGot = 有 pending；totalDamage/guildTotal = 本周期进度；
    resetCount = 到下一个 06:00 边界的秒数（负数）。

对手（排行榜）= 机器人 + 自己（离线单机）；名次按累计伤害排名。
"""
import json
import os
import random

import game_server as GS
import rpc_ids as R

_FREE_PER_DAY = 3
# ③⁷⁹o：官方追加挑战费用（akatuki.swiki.jp「レイドバトル」实锤）：
#   無料3回を消費した後に必要なBC = 50 → 100 → 200 → 350 → 500 → …
# 784 的 cashCount 是**这次要花的 BC 数**（不是已付费次数）；客户端直接把它
# 填进确认框 156「{0}BC を使用し、挑戦しますか？」。
PAID_BC_COSTS = (50, 100, 200, 350, 500)
# 挑战分数单位：客户端 GetChallengeTotalDamageText 把 td 按 ×1000 显示
# （td/10 为"万"、td/100000 为"億"；文本 33=万 / 34=億）。所以服务器累计
# 伤害要 /1000 才是挑战分数（战斗内 227 的 TotalDamage 仍是原始伤害）。
SCORE_DIV = 1000


def _paid_cost(paid_count):
    """第 (paid_count+1) 次付费挑战的 BC 价格。"""
    i = max(0, int(paid_count))
    return PAID_BC_COSTS[min(i, len(PAID_BC_COSTS) - 1)]
# ③⁷⁸续（2026-10-17 レイド世界BOSS 按曜日轮换）：
# 客户端 role 表里 990300-990306 是**七个世界BOSS**（专用大模型 bm001-008、
# 固定 250 万 HP / 0 成长、各自带 24601-24628 専用技能组与 9901-9908 反击）。
# 第五版实机视频（B站 BV16t41127H6 等）确认：BOSS 血量 1000 万、每日 6 时更新、
# 每个曜日不同 BOSS。role 行的 250 万是「基准值」，上位的 990310-990316 是
# 2019 改版的 3000 万同族 —— 所以 1000 万由服务器用 enemy_roles 的 attribute
# 覆盖（RoleData.OnDeserialized resume=true 时先 SetMobRole 再恢复 JSON 属性）。
BOSS_HP_MAX = 10000000       # 1000 万（第五版世界BOSS 血量）
BOSS_LV = 1                  # 固定 1 级（hpr=0，等级不影响 HP；只影响小数值成长）
BOSS_UID = "challenge-boss-1"
# weekday()：月=0 … 日=6。role / commonAtk / spd / 显示名（= 模型名）。
# ③⁷⁹（2026-10-17 用户实图标注）：按游戏内七只世界BOSS图标逐曜日对位——
#   月=ダークレジェンド・アルファ（棕色恶魔 bm007）
#   火=レッドヴィラージ（红龙 bm003）
#   水=デスムーン・アルファ（蓝蛇 bm008）
#   木=ルジョウ（绿鬼 bm006）
#   金=アークデーモン（蓝鬼 bm001）
#   土=ゴールデンスターク（黄机器人 bm005）
#   日=ブランバット（白兔 bm002）
# 图标文件实锤 = servers/_worldboss7_icons/<曜日>_<role>_bmXXX_NN.png。
WEEKDAY_BOSSES = [
    (990300, 24601, 104.0, "ダークレジェンド・アルファ"),  # 月
    (990302, 24609, 106.0, "レッドヴィラージ"),          # 火
    (990301, 24605, 104.0, "デスムーン・アルファ"),      # 水
    (990303, 24613, 102.0, "ルジョウ"),                  # 木
    (990304, 24617, 100.0, "アークデーモン"),            # 金
    (990305, 24621, 100.0, "ゴールデンスターク"),        # 土
    (990306, 24625, 108.0, "ブランバット"),              # 日
]

_NAME_POOL = ["ケビン", "オリビエ", "ジン", "ミュラー", "クローゼ", "キール",
              "アネラス", "ティータ", "エステル", "ヨシュア", "アガット",
              "レン", "リシャール", "アリエッタ", "ヴァルド"]


def _st(conn):
    st = conn.state.setdefault("challenge", {})
    st.setdefault("best", 0)
    st.setdefault("total", 0)
    st.setdefault("guild_total", 0)
    st.setdefault("rank", 50)
    st.setdefault("key", "season-1")
    st.setdefault("best_cycle", _cycle_index())
    return st


def _sync_best_day(st):
    """今日最高记录（784 ベストレコード）按**天**重置（JST 06:00 边界）。

    2026-10-21 用户第 1 条。正常路径由 _tick 在跨日时清零；这里再兜一层：
    即使 _tick 因为旧档/迁移没跑到，只要周期号变了，best 也必须归零，
    不能把昨天的最高记录带进今天。
    """
    cur = _cycle_index()
    if int(st.get("best_cycle") or 0) != cur:
        st["best"] = 0
        st["best_cycle"] = cur
    return st


# ③⁷⁹e（2026-10-17）曾把世界BOSS 进度条 + 工会进度条改成 **10 分钟一重置**
# （测试用）。★ 2026-10-19 用户实报："打死怪物以后右上角的分数显示 0"——
# 10 分钟周期一到 total/best 全清零，玩家过几分钟再看面板就是 0。
# 现恢复**官服模型**（swiki レイドバトル：每日 6:00 结算）：周期 = JST 06:00
# 换日的日序号；跨日时结算上一期 share/guild 档位并清零进度/BOSS 回满。
CYCLE_SECONDS = 86400
_JST_OFFSET = 9 * 3600
_DAY_START_OFFSET = 6 * 3600      # JST 06:00 换日


def _cycle_index():
    """周期编号 = JST 06:00 起的日序号。"""
    import time
    return int((time.time() + _JST_OFFSET - _DAY_START_OFFSET) // CYCLE_SECONDS)


def _cycle_remain():
    """到下一个 JST 06:00 边界的秒数。"""
    import time
    return CYCLE_SECONDS - int(
        (time.time() + _JST_OFFSET - _DAY_START_OFFSET) % CYCLE_SECONDS)


def _game_day():
    """免费出击次数的「一天」= 早上 6 时更新（swiki：ボス更新 6時）。

    ⚠️ ③⁷⁹e 起这个只用于每日 3 次免费；BOSS 血量/奖励进度改用 10 分钟周期。
    """
    import datetime
    return (datetime.datetime.now() - datetime.timedelta(hours=6)).strftime("%Y%m%d")


def _daily(conn):
    st = _st(conn)
    today = _game_day()
    if st.get("day") != today:
        st["day"] = today
        st["free"] = _FREE_PER_DAY
        # ③⁷⁹o：付费次数每天重置（价格阶梯 50→100→… 从第一天重新算）
        st["paid"] = 0
    st.setdefault("free", _FREE_PER_DAY)
    return st


def _snapshot_cycle(st):
    """把刚结束的 10 分钟周期成绩固化为可领取奖励（③⁷⁹e）。

    只按**周期结束时**的 total / guild_total 判定档位（之后进度清零）。
    返回快照 dict（没达成任何档位则 None）。
    """
    total = int(st.get("total") or 0)
    guild = int(st.get("guild_total") or 0)
    cfg = _reward_cfg()
    share_ids = [int(t["id"]) for t in (cfg.get("share") or [])
                 if int(t.get("lower") or 0) <= total]
    guild_ids = [int(t["id"]) for t in (cfg.get("guild") or [])
                 if int(t.get("lower") or 0) <= guild]
    if not share_ids and not guild_ids:
        return None
    pend = st.setdefault("pending", [])
    snap = {"cycle": int(st.get("cycle") or 0),
            "share": share_ids, "guild": guild_ids,
            "total": total, "guild_total": guild, "claimed": False}
    pend.append(snap)
    st["pending"] = pend[-20:]          # 只留最近 20 个周期，防存档膨胀
    return snap


def _tick(conn):
    """周期推进（③⁷⁹e）——所有 Challenge 入口先调它。

    跨过周期边界（每日 JST 06:00）时：
      1) 按上一周期的 total / guild_total 结算 share/guild 档位（存 pending）；
      2) 进度清零（シェア/ギルド两条进度条）；
      3) 世界BOSS 回满 1000 万（进度条重置）。
    注意可以一次跨过多个周期；期间没有战斗 → 成绩没变，只结算一次。
    """
    st = _st(conn)
    cur = _cycle_index()
    # ★ 2026-10-19：周期从"10 分钟"（cycle≈2987xxx）改回"每日 06:00"
    #   （cycle≈20xxx）。旧存档的 cycle 值远大于新值，cur <= old 会让重置
    #   永远不发生（分数一直不清/或状态错乱）。用 cycle_ver 迁移一次：
    #   保留当前 total/best（今天的成绩），只换周期编号，不做结算。
    if int(st.get("cycle_ver") or 0) != 2:
        st["cycle"] = cur
        st["best_cycle"] = cur
        st["cycle_ver"] = 2
        st.pop("claimed_tiers", None)
        st.setdefault("boss_hp", BOSS_HP_MAX)
        st.setdefault("boss_killed", False)
        GS.log("> [レイド] 周期模型迁移：10 分钟 → 每日 JST 06:00"
               "（cycle=%s，进度保留 total=%s best=%s）"
               % (cur, st.get("total"), st.get("best")))
        return
    old = st.get("cycle")
    if old is None:
        st["cycle"] = cur
        st.setdefault("boss_hp", BOSS_HP_MAX)   # 老存档没有这个键
        return
    if cur <= int(old):
        return
    _snapshot_cycle(st)
    st["cycle"] = cur
    st["total"] = 0
    st["guild_total"] = 0
    # ③⁸⁰（2026-10-18 用户："今日最高记录在奖励结算后没有重置"）：
    # best = 784 的ベストレコード（单场最高原始伤害），和 total 一样属于
    # 「本期/今日」成绩，奖励结算（周期重置）时必须一起清零。
    st["best"] = 0
    st["best_cycle"] = cur
    st["boss_hp"] = BOSS_HP_MAX
    st["boss_killed"] = False
    GS.log("> [レイド] 周期重置（cycle %s → %s）：进度清零 / 最高记录清零"
           " / BOSS 回满 / 奖励已结算" % (old, cur))


def _boss_state(conn):
    """本周期 BOSS：返回 (role, commonAtk, spd, name, 剩余HP)。

    HP 跨场次保留（世界BOSS = 全体玩家共享血条；离线单人 = 你自己）。
    **每日 JST 06:00 周期**（_tick）或击杀后 → 回满 1000 万。
    """
    import datetime
    _tick(conn)
    st = _st(conn)
    if int(st.get("boss_hp") or 0) <= 0:
        st["boss_hp"] = BOSS_HP_MAX       # 已讨伐 → 下一只满血
        st["boss_killed"] = False
    idx = datetime.datetime.now().weekday()
    role, atk, spd, name = WEEKDAY_BOSSES[idx]
    return role, atk, spd, name, max(0, int(st.get("boss_hp") or 0))


def _reset_seconds():
    """到下一个 10 分钟周期边界的秒数（客户端显示为负数）。"""
    return -int(_cycle_remain())


# ③⁸⁰（2026-10-18 用户）：排行榜不摆一堆机器人，只保留前三名，伤害固定
# 900万 / 500万 / 200万。两个尺度不同：
#   个人/好友榜：UIChallengeRankBase.settingItem 直接 `hs.ToString()`
#                （ベストレコード = 单场原始伤害）→ 必须发 9,000,000 等原值；
#   公会榜：UIChallengeGuildRank.settingItem 走
#           GetChallengeTotalDamageText（td/10 显示"万"）→ 发 9000 等分数。
_ROBOT_HS = (9_000_000, 5_000_000, 2_000_000)
_ROBOT_HS_SCORE = (9000, 5000, 2000)


def _my_rank_for_best(best):
    """玩家在个人榜的名次（0 基）。没打（best=0）→ 0（客户端显示 --）。"""
    best = int(best or 0)
    if best <= 0:
        return 0
    # 同分时机器人排前面，保证名次唯一
    return sum(1 for hs in _ROBOT_HS if int(hs) >= best)


def _robot(rank):
    rng = random.Random(7000 + int(rank))
    pool = [201, 202, 203, 204, 301, 302, 303, 401, 402, 501, 502, 601, 701]
    rids = rng.sample(pool, 4)
    hs = int(_ROBOT_HS[rank]) if 0 <= int(rank) < len(_ROBOT_HS) else 1000
    return {"uid": "c-npc-%d" % rank, "rank": rank, "hs": hs,
            "playername": "%s#%d" % (rng.choice(_NAME_POOL), rank % 100),
            "ptype": 0, "oid": 0}


_REWARDS = None


def _reward_cfg():
    """challenge_reward.json（build_challenge_rewards.py 从 design 导出）。

    客户端 DesignChallengeForm 的分组：
      rewardType 3 → ShareRewardList（シェア tab，个人累计 totalDamage）
      rewardType 4 → FightRewards（参加賞，每场战斗结算 786 发）
      rewardType 5 → GuildRewards（ギルド tab，guildTotal）
    ⚠️ 2026-10-17 用户报"达成目标后的奖励怎么是分队经验值"：之前占位用
    item 61/62/63，那三件实际是「分隊経験値 +250/+250/+600」——已改为
    设计表真实奖励（推荐状箱/米拉/强化箱/石英BOX/属性セピス箱 等）。
    """
    global _REWARDS
    if _REWARDS is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "challenge_reward.json"), encoding="utf-8") as f:
                _REWARDS = json.load(f)
        except (OSError, ValueError):
            _REWARDS = {"fight": [], "share": [], "guild": []}
    return _REWARDS


def _grant_items(conn, pairs):
    """发物品并返回 ArenaRewardItem 列表 [{id,count}]（客户端 785/786 用）。"""
    granted = []
    for iid, cnt in pairs or []:
        try:
            import items as IT
            IT.grant(conn, int(iid), int(cnt), push=False)
            granted.append({"id": int(iid), "count": int(cnt)})
        except Exception:
            pass
    return granted


def _pending(conn):
    """已结算但还没领取的周期奖励快照（③⁷⁹e）。"""
    _tick(conn)
    return [p for p in (_st(conn).get("pending") or [])
            if not p.get("claimed")]


def _reward_index():
    """(kind, tier_id) → 设计表档位行。"""
    idx = {}
    for kind in ("share", "guild"):
        for t in _reward_cfg().get(kind) or []:
            idx[(kind, int(t["id"]))] = t
    return idx


def _merge_items(items):
    """把 [{id,count}] 按 id 合并（多档位可能重复给同一件）。"""
    order, counts = [], {}
    for it in items or []:
        iid = int(it.get("id") or 0)
        cnt = int(it.get("count") or 0)
        if iid <= 0 or cnt <= 0:
            continue
        if iid not in counts:
            order.append(iid)
            counts[iid] = 0
        counts[iid] += cnt
    return [{"id": i, "count": counts[i]} for i in order]


def _claim_pending(conn):
    """领取所有「重置时已结算」的周期奖励 → (share_items, guild_items, last)。

    ③⁷⁹e：领取内容在**周期重置时**就已经按当时的成绩算好；这里只发货。
    一次 529 会把所有未领周期合并成一包（"重置后一次性领取"）。
    没有已结算快照时返回空（客户端弹「未达成」，只能靠战斗拿参加賞）。
    """
    _tick(conn)
    st = _st(conn)
    idx = _reward_index()
    share, guild = [], []
    last = None
    for p in st.get("pending") or []:
        if p.get("claimed"):
            continue
        for kind, ids, bucket in (("share", p.get("share") or [], share),
                                  ("guild", p.get("guild") or [], guild)):
            for iid in ids:
                t = idx.get((kind, int(iid))) or {}
                bucket.extend(_grant_items(conn, t.get("items")))
        p["claimed"] = True
        last = p
    st["pending"] = [p for p in (st.get("pending") or [])
                     if not p.get("claimed")]
    return _merge_items(share), _merge_items(guild), last


def _grant_fight(conn):
    """参加賞（每场战斗结束发一次）→ ArenaRewardItem 列表。"""
    return _grant_items(conn, _reward_cfg().get("fight"))


def push_784(conn):
    st = _daily(conn)
    _tick(conn)                     # ③⁷⁹e：跨周期先结算+清零
    _sync_best_day(st)              # 今日最高记录按天重置（兜底）
    # ③⁸⁰：名次按**ベストレコード**（best，原始伤害）与三个机器人的固定记录
    # 动态排序；没打（best=0）→ 客户端显示 "--"。
    st["rank"] = _my_rank_for_best(st.get("best"))
    pending = len(_pending(conn))
    # s32[7] = guildTotal（工会目标进度条，客户端 UIChallengeReward 用
    # ProgressiveAward.RefreshProgress 显示「{0}%達成」）。
    # ③⁷⁹e：total / guildTotal 都是**本周期**成绩，周期边界清零。
    # rewardsGot = 已有"重置时结算好"的奖励可领（未到重置点恒 0）。
    conn.push(R.C_CHALLENGE, uint32=[[784]],
              sint32=[[int(st.get("rank") if st.get("rank") is not None
                            else 50), int(st.get("best") or 0),
                       int(st.get("free") or 0),
                       1 if pending > 0 else 0,
                       int(st.get("total") or 0),
                       # ③⁷⁹o：cashCount = 本次追加挑战要花的 BC（官方阶梯
                       # 50→100→200→350→500），不是已付费次数。
                       _paid_cost(st.get("paid") or 0),
                       _reset_seconds(),
                       int(st.get("guild_total") or 0)]],
              strings=[[str(st.get("key") or "season-1")]])


def add_progress(conn, amount):
    """GM：世界BOSS 进度条伤害 +amount（**原始伤害**，如 50 亿）。

    全服进度（784 totalDamage）与工会进度（guildTotal）**同时**增加。
    客户端 GetChallengeTotalDamageText 按 ×1000 显示，所以存储层加
    amount//1000；不足 1000 的零头丢弃。返回 (total, guild_total)。
    """
    st = _st(conn)
    score = max(0, int(amount)) // 1000
    st["total"] = int(st.get("total") or 0) + score
    st["guild_total"] = int(st.get("guild_total") or 0) + score
    push_784(conn)
    return int(st["total"]), int(st["guild_total"])


def _rankings(conn):
    st = _sync_best_day(_st(conn))
    # ③⁸⁰（2026-10-18 用户实机截图）：
    #   * 个人/好友榜的「ベストレコード」列直接显示 hs.ToString()（原始伤害），
    #     所以机器人必须是 9,000,000 / 5,000,000 / 2,000,000；
    #   * 没打过（best=0）→ **玩家不上榜**（旧版无条件插一条 Player 0，
    #     还和机器人同 rank 0 → 截图里两个"1位"）；
    #   * 打过 → 按 best（单场最高伤害）与机器人一起降序排序，名次从 0 重排；
    #   * 玩家名用 conn.state["player_name"]（275 改名写入），不再写死 "Player"。
    my_best = int(st.get("best") or 0)
    my_name = str(conn.state.get("player_name") or "Player")
    entries = [(int(ro["hs"]), ro) for ro in
               (_robot(r) for r in range(len(_ROBOT_HS)))]
    if my_best > 0:
        entries.append((my_best, {"uid": "challenge-me",
                                  "playername": my_name,
                                  "ptype": 0, "oid": ""}))
    entries.sort(key=lambda e: -e[0])
    my_rank = next((rk for rk, (hs, ro) in enumerate(entries)
                    if ro.get("uid") == "challenge-me"), 0)
    st["rank"] = my_rank if my_best > 0 else 0
    # 787 好友榜：entries = 3 机器人（+ 有记录时自己）。uid/rank/hs 三键。
    fstrs = []
    for rk, (hs, ro) in enumerate(entries):
        fstrs.append(json.dumps({"uid": ro["uid"], "rank": rk, "hs": int(hs)},
                                ensure_ascii=False))
    conn.push(R.C_CHALLENGE, uint32=[[787]], sint32=[[]], strings=[fstrs])
    # 788 总榜：ints 与 strs 成对（rank, hs）；玩家名 = code name。
    t_ints, t_strs = [], []
    for rk, (hs, ro) in enumerate(entries):
        t_ints += [rk, int(hs)]
        t_strs.append(json.dumps({"uid": ro["uid"],
                                  "playername": ro.get("playername") or my_name,
                                  "ptype": 0, "pid": ""}, ensure_ascii=False))
    conn.push(R.C_CHALLENGE, uint32=[[788]], sint32=[t_ints],
              strings=[t_strs])
    # 789 公会榜（③⁷⁸ 前恒发空 → 用户"工会排名没有显示"）：s32 = N×2
    # (rank, hs)，str = "公会名@guildId@ptype@pid"（客户端 UIChallengeGuildRank
    # .settingItem：Split('@') 必须 4 段，array[2] 要能 Convert.ToInt32）。
    # 公会榜走 GetChallengeTotalDamageText（td/10 显示"万"）→ 机器人用
    # _ROBOT_HS_SCORE（9000/5000/2000 = 900/500/200万）；自家公会有分才上榜。
    g_total = int(st.get("guild_total") or 0)   # 离线单人：公会合计=个人累计
    gentries = []
    try:
        import guild as _G
        for rk, npg in enumerate((_G._npcs() or [])[:len(_ROBOT_HS_SCORE)]):
            gentries.append((int(_ROBOT_HS_SCORE[rk]), npg))
    except Exception:
        pass
    g = conn.state.get("guild")
    if g and g_total > 0:
        gentries.append((g_total, {"name": str(g.get("name") or "Guild"),
                                   "uid": str(g.get("uid") or "g-local-1")}))
    gentries.sort(key=lambda e: -e[0])
    g_ints, g_strs = [], []
    for rk, (hs, npg) in enumerate(gentries):
        g_ints += [rk, int(hs)]
        g_strs.append("%s@%s@0@"
                      % (str(npg["name"]).replace("@", "#"), npg["uid"]))
    conn.push(R.C_CHALLENGE, uint32=[[789]], sint32=[g_ints], strings=[g_strs])


def _enemy_role_data(role, hp, hp_max=None):
    """enemy_roles 用的完整 RoleData JSON（hp_max 缺省 = BOSS_HP_MAX）。

    ★ 关键：resume=true。客户端 RoleData.OnDeserializedMethod 在 resume 时
      先 SetMobRole(id, level, uid) 算出该级属性，**再**把 JSON 里 attribute
      的每个键覆盖回去 —— 所以 {"1":hp,"2":max} 就是「显示 1000 万血」。
      attribute 的完整键集也一起给（LuaTableConverter 会**替换**整个字典，
      缺键的 getter 会 KeyNotFoundException —— 例如 SetBattleRole 里的
      Cp += PlusCpEnemy 就要求 key 5 必须存在）。
    """
    attr = {
        "1": float(hp),           # Hp
        "2": float(BOSS_HP_MAX if hp_max is None else hp_max),  # MaxHp
        "5": 0.0,                 # Cp（SetBattleRole 会加 PlusCpEnemy）
        "15": 0.0, "16": 0.0, "17": 0.0, "18": 0.0,
        "19": 0.0, "20": 0.0, "21": 0.0,
        "22": 0.0, "23": 0.0,
        "24": 100.0, "25": 0.0,   # TotalDamageRate / Point
        "26": 0.0, "27": 0.0,
        "31": 0.0, "32": 0.0,     # Friendship / Luck
        "41": 100.0, "42": 100.0, "43": 100.0, "44": 100.0,
        "45": 100.0, "46": 100.0, "47": 100.0,
        "48": 100.0, "49": 0.0,   # CpCostRate / Point
        "51": 0.0, "52": 0.0, "53": 0.0, "54": 0.0,
        "55": 0.0, "56": 0.0, "57": 0.0,
    }
    return {
        "id": int(role),
        "level": BOSS_LV,
        "uid": BOSS_UID,
        "resume": True,
        "appear": True,
        "faction": 1,
        "attribute": attr,
        "crafts": [],
        "equipment": [0, 0, 0],
        "equipment_lv": [0, 0, 0],
        "equipment_item": {},
        "orbment": [0, 0, 0, 0, 0, 0, 0],
        "quartz": [0, 0, 0, 0, 0, 0, 0],
        "quartz_lv": [0, 0, 0, 0, 0, 0, 0],
    }


def _start_battle(conn):
    """推 StartBattle：本日曜日的世界BOSS 1 只（battle type=2 = Challenge）。"""
    import battle as B
    role, atk, spd, name, hp = _boss_state(conn)
    conn.state["battle_type"] = 2
    conn.state["challenge_battle"] = True
    conn.state["challenge_dmg"] = 0
    conn.state["challenge_boss"] = {"role": role, "name": name,
                                    "hp_before": hp, "hp_max": BOSS_HP_MAX,
                                    "cycle": _cycle_index()}
    spec = {
        "roles": [role],
        "uids": [BOSS_UID],
        # ⚠️ 必须是客户端 mob_group 设计表里真实存在的 id！
        # 2026-10-16 实机（用户报"点出击没反应"）：此前是自造 id 999001，
        # 客户端 SetBattleRole/InitBattle 都先做
        #   form.GetRow<DesignMobGroupRow>(battleInput.mobGroupId)
        # → null → row.PlusCpPlayer 处 NullReferenceException → HandleServerStart
        # 中断、战斗永不开始（面板已关、啥也没发生）。mob_group 表 18475 行
        # 无 999001（无任何 ≥900000 行）。用 MOB_GROUP_ID(1)（野外战斗实测值）。
        "group": B.MOB_GROUP_ID,
        "lv": BOSS_LV,
        "spds": [spd],
        "hps": [float(hp)],
        "hp_override": True,          # 服务器血量账本直接按剩余 HP 起
        # 敌方普攻必须用该 BOSS 的 _commonAtk（24601 等）——用通用 9001 会
        # "Skill:(nm001_atk) doesn't preload" 卡演出（模型预载只含它自己的技能）。
        "atk": int(atk),
        "atk_list": [int(atk)],
        "enemy_art_rate": 0,          # 世界BOSS 只用普攻（技能演出后续再做）
        "cls": 0,
        "scene": 0,
        "trigger_id": 0,
        # enemy_roles 直传：客户端不再按 mob_ids 克隆（否则场上两只）
        "client_mob_ids": [],
        "total_mob_ids": [int(role)],  # PreLoadRoleID：预载模型/技能/反击
        "enemy_roles": [_enemy_role_data(role, hp)],
    }
    B.run_auto_battle(conn, spec)
    GS.log("> [レイド] 本日 BOSS %s（role %s / spd %s）剩余 HP %s / %s"
           % (name, role, spd, hp, BOSS_HP_MAX))


def on_battle_end(conn):
    """战斗结算收尾（battle.push_end_reward 调）：落账 + 推 786。"""
    st = _st(conn)
    dmg = int(conn.state.pop("challenge_dmg", 0) or 0)
    boss = conn.state.pop("challenge_boss", None)
    conn.state.pop("challenge_battle", None)
    conn.state.pop("battle_type", None)
    # ③⁷⁹e：先推进 10 分钟周期。战斗跨过周期边界时，这场伤害算到**新周期**
    # （旧周期成绩已在 _tick 里结算完、进度已清零）。
    start_cycle = int((boss or {}).get("cycle") or _cycle_index())
    _tick(conn)
    _sync_best_day(st)
    crossed = _cycle_index() != start_cycle
    if dmg > 0:
        # ③⁷⁹o：挑战分数 = 原始伤害 / 1000。客户端 GetChallengeTotalDamageText
        # 把分数按 ×1000 显示（td/10 = "万"，td/100000 = "億"）；不除的话
        # 一场 1000 万伤害的 BOSS 战会显示成 100.0 億（用户实报）。
        score = int(dmg) // SCORE_DIV
        # 进度条（シェア / ギルド）：本周期累计。离线单人：公会合计=个人累计。
        st["total"] = int(st.get("total") or 0) + score
        st["guild_total"] = int(st.get("guild_total") or 0) + score
        # ベストレコード：单场原始伤害（客户端 mHighScore 直接 n0 显示）
        if dmg > int(st.get("best") or 0):
            st["best"] = dmg
        st["best_cycle"] = _cycle_index()      # 今日最高记录所属周期
        # ③⁸⁰：名次 = 按ベストレコード与三个固定机器人降序排序后的位置。
        st["rank"] = _my_rank_for_best(st.get("best"))
        try:
            import achv as A
            A.on_raid(conn, dmg)          # raid_all 三层计数（3491-3500 等）
        except Exception:
            pass
    if boss and dmg > 0:
        # 世界BOSS 血条跨场次累计（全体共享；离线单人 = 自己）
        if crossed:
            st["boss_hp"] = max(0, int(st.get("boss_hp") or 0) - dmg)
        else:
            st["boss_hp"] = max(0, int(boss.get("hp_before") or 0) - dmg)
        if st["boss_hp"] <= 0 and not st.get("boss_killed"):
            st["boss_killed"] = True
            GS.log("> [レイド] ★ 討伐達成：%s（本周期累计伤害 %s）"
                   % (boss.get("name"), int(st.get("total") or 0)))
    # 786 battle_end_reply：参加賞（每场一次）[{id,count}]
    granted = _grant_fight(conn)
    conn.push(R.C_CHALLENGE, uint32=[[786]], sint32=[[]],
              strings=[[json.dumps(granted, ensure_ascii=False)]])
    # ③⁷⁹o：公会的「メンバー」排名读 GuildMember.Contribution
    # （challenge 面板 Refresh_RankGuildMember）→ 战后刷新一次 562，
    # 否则工会个人排名里自己的分数一直是 0。
    if conn.state.get("guild"):
        try:
            import guild as _G
            _G.push_members(conn)
        except Exception:
            pass
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    GS.log("> [レイド] 一场结束：伤害 %s（累计 %s / 最高 %s / 第 %s 位 / BOSS 剩余 %s）奖励 %s"
           % (dmg, st.get("total"), st.get("best"), int(st.get("rank") or 0) + 1,
              st.get("boss_hp"), granted))
    # 战后面板重开：客户端靠 786 自己 RefreshUIChallenge(4)


def handle(conn, u32, u64, s32, strs):
    cmd = u32[0][0] if u32 and u32[0] else 0

    if cmd == 272:                           # sync
        push_784(conn)
        _rankings(conn)
        return

    if cmd == 528:                           # fight [0=免费 / 1=BC]
        st = _daily(conn)
        paid = bool(int((s32[0] or [0])[0])) if s32 and s32[0] else False
        if paid:
            import currency as C
            cost = _paid_cost(st.get("paid") or 0)
            if C.get(conn, 1) < cost:
                conn.push(R.C_CHALLENGE, uint32=[[65535]], sint32=[[2557]])
                GS.log("> [レイド] BC 不足（%s < %s），拒绝付费挑战"
                       % (C.get(conn, 1), cost))
                return
            C.spend(conn, [(1, cost)])
            st["paid"] = int(st.get("paid") or 0) + 1
            GS.log("> [レイド] 付费挑战 #%s：花费 %s BC"
                   % (st["paid"], cost))
        else:
            if int(st.get("free") or 0) <= 0:
                conn.push(R.C_CHALLENGE, uint32=[[65535]], sint32=[[2555]])
                GS.log("> [レイド] 免费次数用尽，拒绝")
                return
            st["free"] = int(st["free"]) - 1
        _start_battle(conn)
        GS.log("> [レイド] 出击（%s）剩余免费 %s"
               % ("付费" if paid else "免费", st.get("free")))
        return

    if cmd == 529:                           # reward_get（领取周期结算奖励）
        st = _st(conn)
        share_items, guild_items, last = _claim_pending(conn)
        # ③⁷⁹e：确认框里的"前回合计"用**已结算周期**的成绩（本周期已清零）。
        # 一次领多个周期时取最近一个周期的成绩显示。
        total = int((last or {}).get("total") or 0)
        guild_total = int((last or {}).get("guild_total") or 0)
        # ⚠️ ③⁷⁹b：JSON 必须是 **Lua 表式数组**（[[{id,count},…]]），不能是
        # 对象（{"0":[…]}）！客户端用 LuaTableConverter 反序列化
        # Dictionary<int, List<ArenaRewardItem>>：
        #   * StartArray → 逐元素 Convert.ChangeType(i+1, int) 当 key，值用
        #     JToken.ToObject<List<ArenaRewardItem>>()（**不带自定义 converter**）
        #     → 正常解析；
        #   * StartObject → serializer.Populate 递归，嵌套 List 又被同一个
        #     converter 接管 → PopulateObject 对非空数组直接
        #     throw "not supported" → 客户端日志 "decode ... json error!"，
        #     奖励报告不弹（用户 13:57:53 实机日志实锤）。
        # 空 → "[]"（客户端 Count==0 → 弹「未达成」文案）。
        share_json = (json.dumps([share_items], ensure_ascii=False)
                      if share_items else "[]")
        guild_json = (json.dumps([guild_items], ensure_ascii=False)
                      if guild_items else "[]")
        # s32[0]=前回全ワールド合计 / s32[1]=前回ギルド合计（>0 才显示第二行）
        # ⚠️ ③⁷⁹：**两个 JSON 必须在同一个 strings 桶里**——客户端
        # PlayerChallengeClientCmdRT.build 只 pop strings[0]；
        # ChallengeRewardGetReply 要求 strargs.Count==2 才处理，分成两个
        # 桶时客户端只收到 1 个字符串 → 直接 return（用户实报"领取点了没反应"）。
        conn.push(R.C_CHALLENGE, uint32=[[785]],
                  sint32=[[total, guild_total]],
                  strings=[[share_json, guild_json]])
        # ③⁷⁹o：领完奖励后立刻重推 784（rewardsGot=0），让「報酬受取」
        # 变灰、「出撃（準備）」恢复可点——否则客户端 hasReward 仍是旧值，
        # 必须退出面板再进来（272 重新 sync）才更新。用户实报 2026-10-18。
        try:
            push_784(conn)
        except Exception:
            pass
        # ③⁷⁹b：领取状态必须**立刻落盘**。_grant_items 每发一件都会 items._persist
        # → Q.persist，但那时 claimed_tiers 还没写回（在 _claim_tiers 末尾才写）
        # ——实机落盘里出现"物品已入账、claimed_tiers 仍为空"的窗口：若在下次
        # persist 前重启，玩家可以重复领取。这里在发完/标记后补一次。
        try:
            import quests as _Q
            _Q.persist(conn)
        except Exception:
            pass
        GS.log("> [レイド] 领取周期奖励：シェア %d 件 / ギルド %d 件"
               "（周期成绩 share %s / guild %s）"
               % (len(share_items), len(guild_items), total, guild_total))
        return

    GS.log("! [レイド] 未处理 cmd=%s" % cmd)
