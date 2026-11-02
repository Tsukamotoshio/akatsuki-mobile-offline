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
import threading
import world_boss as WB

import game_server as GS
import rpc_ids as R
import server_config as SC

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
BOSS_HP_MAX = 3000000        # 300 万（2026-10-28 用户指定）
BOSS_LV = 1                  # 固定 1 级（hpr=0，等级不影响 HP；只影响小数值成长）
BOSS_UID = "challenge-boss-1"
# ★ 2026-10-28 用户指定：七只世界BOSS统一基础属性（截图值）。
# 这些值同时写进 enemy_roles.attribute（客户端显示/敌方伤害）和
# spec["defs"]/["adfs"]（player_damage 的减伤基数）——只改一边不够：
# player_damage 优先读 spec["defs"]，不读 enemy_roles。
BOSS_BASE_ATTRS = {
    1: 3000000.0,   # Hp
    2: 3000000.0,   # MaxHp
    6: 3800.0,      # Str（2026-10-28 用户第 9 条：七只统一 3800）
    7: 0.0,         # Def
    8: 3800.0,      # Ats（同上）
    9: 0.0,         # Adf
    10: 95.0,       # Spd
    11: 6.0,        # Mov
    12: 77.0,       # Dex
    13: 15.0,       # Agl
    14: 0.0,        # Rng
}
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
# 2026-10-28：全部 SPD 统一 95（用户指定基础属性）。
WEEKDAY_BOSSES = [
    (990300, 24601, 95.0, "ダークレジェンド・アルファ"),  # 月
    (990302, 24609, 95.0, "レッドヴィラージ"),          # 火
    (990301, 24605, 95.0, "デスムーン・アルファ"),      # 水
    (990303, 24613, 95.0, "ルジョウ"),                  # 木
    (990304, 24617, 95.0, "アークデーモン"),            # 金
    (990305, 24621, 95.0, "ゴールデンスターク"),        # 土
    (990306, 24625, 95.0, "ブランバット"),              # 日
]

# 2026-10-25 用户指定：世界BOSS战斗背景（battle_scene 表行 id，不是 bNN 数字：
#   行 18=b08 / 19=b09 / 20=b10 / 21=b11 / 22=b12 / 23=b13 / 24=b14）
# 曜日：月=b08 / 火=b10 / 水=b09 / 木=b11 / 金=b12 / 土=b13 / 日=b14
WORLD_BOSS_SCENES = (18, 20, 19, 21, 22, 23, 24)


def boss_scene(idx):
    """曜日下标（0=月…6=日）→ battle_scene 行 id。"""
    return int(WORLD_BOSS_SCENES[int(idx) % 7])


def scene_for_role(role):
    """世界BOSS role → 对应曜日的背景；未知 role 用当前曜日。"""
    role = int(role or 0)
    for i, row in enumerate(WEEKDAY_BOSSES):
        if int(row[0]) == role:
            return int(WORLD_BOSS_SCENES[i])
    return int(WORLD_BOSS_SCENES[_game_weekday()])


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


# ---------------------------------------------------------------------------
# 2026-10-31 用户：世界目标（シェア）改为**全服玩家合计**（swiki 官服语义：
# 「チャレンジしたプレイヤー全員が与えた累積ダメージ」）。每个账号的
# challenge.total 仍保留（个人统计/ベスト用），但 784 的 totalDamage 和周期
# 结算的シェア档位改用共享账本。账本按 JST 06:00 周期累积、跨账号/跨重启
# 保留在 data/world/raid_ledger.json；历史保留最近 20 个有进度的周期，
# 供晚登录的玩家按参加周期查当时的全服合计。
# 离线版冻结：不启用账本，仍是个人累计（OnlineRules 才生效）。
# ---------------------------------------------------------------------------
_LEDGER_LOCK = threading.RLock()
_LEDGER = None
_LEDGER_PATH = None          # 测试可覆盖成临时文件


def _ledger_path():
    global _LEDGER_PATH
    if _LEDGER_PATH:
        return _LEDGER_PATH
    return os.path.join(SC.DATA_DIR, "world", "raid_ledger.json")


def _ledger_load():
    global _LEDGER
    if _LEDGER is not None:
        return _LEDGER
    d = None
    try:
        with open(_ledger_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = None
    if not isinstance(d, dict):
        d = {}
    hist = []
    for h in d.get("history") or []:
        try:
            hist.append({"cycle": int(h.get("cycle") or 0),
                         "total": int(h.get("total") or 0)})
        except (TypeError, ValueError):
            continue
    _LEDGER = {
        "cycle": int(d.get("cycle") or 0),
        "total": int(d.get("total") or 0),
        "history": hist[-20:],
    }
    return _LEDGER


def _ledger_save(d):
    p = _ledger_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, p)
    except OSError as e:                    # noqa: BLE001
        GS.log("! [レイド] 共享账本写入失败：%s %s" % (type(e).__name__, e))


def _ledger_sync_locked(cur):
    """把账本推进到 cur 周期；上一个有进度的周期进 history。"""
    d = _ledger_load()
    cur = int(cur)
    if int(d["cycle"]) != cur:
        old_cycle = int(d["cycle"])
        old_total = int(d["total"])
        if old_cycle and old_total > 0:
            hist = [h for h in d["history"]
                    if int(h.get("cycle") or 0) != old_cycle]
            hist.append({"cycle": old_cycle, "total": old_total})
            d["history"] = sorted(
                hist, key=lambda h: int(h.get("cycle") or 0))[-20:]
        d["cycle"] = cur
        d["total"] = 0
        _ledger_save(d)
    return d


def _ledger_add(score):
    """战斗伤害计入全服合计（score = 原始伤害/1000）。返回新合计。"""
    score = max(0, int(score or 0))
    if score <= 0:
        return _ledger_total()
    with _LEDGER_LOCK:
        d = _ledger_sync_locked(_cycle_index())
        d["total"] = int(d["total"]) + score
        _ledger_save(d)
        return int(d["total"])


def _ledger_total():
    with _LEDGER_LOCK:
        return int(_ledger_sync_locked(_cycle_index())["total"])


def _ledger_total_for(cycle):
    """指定周期的全服合计（当前周期或 history；找不到返回 0）。"""
    cycle = int(cycle or 0)
    if cycle <= 0:
        return 0
    with _LEDGER_LOCK:
        d = _ledger_sync_locked(_cycle_index())
        if cycle == int(d["cycle"]):
            return int(d["total"])
        for h in d["history"]:
            if int(h.get("cycle") or 0) == cycle:
                return int(h.get("total") or 0)
    return 0


def _game_day():
    """游戏内「今天」= JST 06:00 换日（swiki：ボス更新 6時）。

    ⚠️ 2026-10-24 用户实报「世界BOSS怎么现在就换了」：旧实现用**本地时间**
    -6h（中国 UTC+8），而官服是 JST 06:00 = 中国 05:00，提前了 1 小时；
    更严重的是 `_boss_state` 直接用本地 `weekday()`，中国 00:00 就换 BOSS，
    比 JST 06:00 早 5 小时。统一改用 epoch + JST/6 时偏移。
    """
    import time
    return time.strftime(
        "%Y%m%d", time.gmtime(
            time.time() + _JST_OFFSET - _DAY_START_OFFSET))


def _game_weekday():
    """游戏内曜日（JST 06:00 换日；周一=0 … 周日=6）。"""
    import time
    days = int((time.time() + _JST_OFFSET - _DAY_START_OFFSET)
               // CYCLE_SECONDS)
    # Unix epoch 1970-01-01 = 周四（Python weekday 3）
    return (days + 3) % 7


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


def _snapshot_cycle(st, share_total=None):
    """把刚结束的周期成绩固化为可领取奖励（③⁷⁹e）。

    只按**周期结束时**的成绩判定档位（之后进度清零）。
    `share_total`：世界（シェア）档位用的合计；None = 用个人 st.total
    （离线版）。在线/开发版由调用方传共享账本里该周期的全服合计。
    返回快照 dict（没达成任何档位则 None）。
    """
    total = int(st.get("total") or 0) if share_total is None \
        else int(share_total or 0)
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
    if SC.ONLINE_RULES:
        # 全服合计：只有**参加过的玩家**才有シェア/ギルド档位
        # （swiki「参加が条件」）。合计取共享账本里该周期的成绩。
        part = int(st.get("participated_cycle") or 0)
        legacy = False
        # 旧档没有 participated_cycle：有本周期个人进度就视为参加过。
        if not part and int(st.get("total") or 0) > 0:
            part = int(old)
            legacy = True
        if part and part == int(old):
            stotal = _ledger_total_for(part)
            # 账本上线前的旧周期没有共享合计（=0）→ 不补发旧档位，
            # 避免降档后把以前的个人进度一次性兑成奖励。
            if not legacy or stotal > 0:
                _snapshot_cycle(st, share_total=stotal)
    else:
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
    **每日 JST 06:00 周期**（_tick）或击杀后 → 回满 300 万。
    """
    import datetime
    _tick(conn)
    st = _st(conn)
    # 旧存档的 boss_hp 可能还是 1000 万：新上限 300 万，超出即夹到上限。
    if int(st.get("boss_hp") or 0) > BOSS_HP_MAX:
        st["boss_hp"] = BOSS_HP_MAX
    if int(st.get("boss_hp") or 0) <= 0:
        st["boss_hp"] = BOSS_HP_MAX       # 已讨伐 → 下一只满血
        st["boss_killed"] = False
    # 2026-10-24：按游戏内曜日（JST 06:00 换日），不再用本地 weekday()
    idx = _game_weekday()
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
    """玩家在个人榜的名次（0 基）。没打（best=0）→ 0（客户端显示 --）。

    2026-10-31 用户：**在线版排行榜剔除机器人**，只剩真实玩家 →
    有成绩就是第 1（rank 0）。离线版冻结，仍与三个固定机器人比较。
    """
    best = int(best or 0)
    if best <= 0:
        return 0
    if SC.ONLINE_RULES:
        return 0
    # 离线版（冻结）：同分时机器人排前面，保证名次唯一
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
    """发物品并返回 ArenaRewardItem 列表 [{id,count}]（客户端 785/786 用）。

    ⚠️ 2026-11-02 玩家反馈（世界BOSS 结算奖励"重启后才在鉴定栏看到"）：
    旧实现 `push=False` —— 物品只进服务器账本，客户端背包/鉴定列表不刷新，
    必须重登（重新全量同步）才显示。领取 785 的奖励必须**即时**推 145。
    """
    granted = []
    for iid, cnt in pairs or []:
        try:
            import items as IT
            IT.grant(conn, int(iid), int(cnt), push=True)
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


def _world_total(st):
    """784 的 totalDamage：在线/开发 = 全服合计；离线 = 个人累计。"""
    return _ledger_total() if SC.ONLINE_RULES else int(st.get("total") or 0)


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
                       _world_total(st),
                       # 2026-10-27 用户第 3 条：BC 追加挑战已禁用 → 恒 0，
                       # 客户端不会显示 BC 追加确认的花费。
                       0,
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
    if SC.ONLINE_RULES and score:
        _ledger_add(score)                       # GM 加的进度也进全服合计
        st["participated_cycle"] = _cycle_index()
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
    # 2026-10-31 用户：在线版排行榜剔除机器人（只剩真实玩家/公会）；
    # 离线版冻结，保留原三个固定机器人。
    if SC.ONLINE_RULES:
        entries = []
    else:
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
    g_total = int(st.get("guild_total") or 0)   # 本服公会=单人，合计=个人累计
    gentries = []
    if not SC.ONLINE_RULES:                     # 在线版剔除 NPC 公会机器人
        try:
            import guild as _G
            for rk, npg in enumerate(
                    (_G._npcs() or [])[:len(_ROBOT_HS_SCORE)]):
                gentries.append((int(_ROBOT_HS_SCORE[rk]), npg))
        except Exception:
            pass
    # 旧 g-local-1 -> g-0001 等唯一 ID（排行榜第二行 guildId 段）
    if SC.ONLINE_RULES:
        try:
            import guild as _Gh
            _Gh.heal_guild_uid(conn)
        except Exception:
            pass
    g = conn.state.get("guild")
    if g and g_total > 0:
        gentries.append((g_total, {"name": str(g.get("name") or "Guild"),
                                   "uid": str(g.get("uid") or "g-local-1"),
                                   "master": (str(conn.state.get("player_name")
                                                  or "")
                                              if SC.ONLINE_RULES else "")}))
    gentries.sort(key=lambda e: -e[0])
    g_ints, g_strs = [], []
    for rk, (hs, npg) in enumerate(gentries):
        g_ints += [rk, int(hs)]
        # 2001621 = "{0} [[92FF00]{1}[-]]"（guildId [PSN ID]）。
        # PC 没有 PSN，dev/online 第 4 段改为会长名；客户端 PName 补丁
        # 放行非空 pid。离线版冻结，保持空第 4 段。
        _master = str(npg.get("master") or "").replace("@", "#")
        g_strs.append("%s@%s@0@%s"
                      % (str(npg["name"]).replace("@", "#"),
                         npg["uid"], _master))
    conn.push(R.C_CHALLENGE, uint32=[[789]], sint32=[g_ints], strings=[g_strs])


def _enemy_role_data(role, hp, hp_max=None, lv=None, attrs=None):
    """enemy_roles 用的完整 RoleData JSON（hp_max 缺省 = BOSS_HP_MAX）。

    ★ 关键：resume=true。客户端 RoleData.OnDeserializedMethod 在 resume 时
      先 SetMobRole(id, level, uid) 算出该级属性，**再**把 JSON 里 attribute
      的每个键覆盖回去 —— 所以 {"1":hp,"2":max} 就是「显示 1000 万血」。
      attribute 的完整键集也一起给（LuaTableConverter 会**替换**整个字典，
      缺键的 getter 会 KeyNotFoundException —— 例如 SetBattleRole 里的
      Cp += PlusCpEnemy 就要求 key 5 必须存在）。
    `attrs`（可选）：{RoleAttribute: value}，用于战斗设置工具的 DEF/ADF/
      SPD 覆盖（7=Def / 9=Adf / 10=Spd，见反编译 RoleAttribute 枚举）。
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
    # 世界BOSS统一基础属性（2026-10-28）。HP/MaxHP 由 hp / hp_max 参数决定，
    # 这里只补其余键；GM 战斗设置工具的覆盖最后再叠上去。
    if WB.is_boss_role(role):
        for _k, _v in BOSS_BASE_ATTRS.items():
            if int(_k) in (1, 2):
                continue
            attr[str(int(_k))] = float(_v)
    for _k, _v in (attrs or {}).items():
        try:
            attr[str(int(_k))] = float(_v)
        except (TypeError, ValueError):
            continue
    return {
        "id": int(role),
        "level": int(BOSS_LV if lv is None else max(1, int(lv))),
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


def _boss_override(role):
    """战斗设置工具对世界BOSS的覆盖（楼层键 worldboss:<role> / uid wb-<role>）。"""
    try:
        import mob_overrides as MO
        return MO.get("worldboss:%d" % int(role), "wb-%d" % int(role)) or {}
    except Exception:
        return {}


_RB_INFO = None


def _rb_info(role):
    """role_battle_info.json 的 _commonAtk/spd（替换 BOSS 角色时兜底用）。"""
    global _RB_INFO
    if _RB_INFO is None:
        import io
        import json as _j
        import os
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "role_battle_info.json")
        try:
            with io.open(p, encoding="utf-8") as f:
                _RB_INFO = _j.load(f) or {}
        except (OSError, ValueError):
            _RB_INFO = {}
    return _RB_INFO.get(str(int(role))) or {}


def _apply_boss_override(role, atk, spd, hp, name, ov):
    """把 mob_overrides 的覆盖合并到世界BOSS战斗参数（可离线测试）。

    返回 dict：role/atk/spd/hp/hp_max/lv/def/adf/name/overridden。
    * `lv` 同时改 spec 和 enemy_roles.level（客户端按该级算基础属性）；
    * `def`/`adf` 直接写 spec["defs"]/["adfs"]（player_damage 优先读）；
    * `hp` 是**每场固定起始血量**（覆盖共享血条读数；结算仍按该场扣账本）；
    * `atk` 是普攻技能 id（必须属于目标 role 的预载技能，否则演出卡住）。
    """
    out = {"role": int(role), "atk": int(atk), "spd": float(spd),
           "hp": float(hp), "hp_max": float(BOSS_HP_MAX),
           "lv": int(BOSS_LV), "def": None, "adf": None, "name": name,
           "overridden": bool(ov)}
    if not ov:
        return out
    r = int(ov.get("role") or 0)
    if r and r != out["role"]:
        out["role"] = r
        rb = _rb_info(r)
        if rb.get("atk"):
            out["atk"] = int(rb["atk"])
        if rb.get("spd") is not None:
            out["spd"] = float(rb["spd"])
        out["name"] = "role %d" % r
    if ov.get("lv") is not None:
        out["lv"] = max(1, int(ov["lv"]))
    if ov.get("hp") is not None:
        out["hp"] = float(ov["hp"])
        out["hp_max"] = max(out["hp"],
                            float(ov.get("hp_max") or out["hp"]))
    if ov.get("spd") is not None:
        out["spd"] = float(ov["spd"])
    if ov.get("atk"):
        out["atk"] = int(ov["atk"])
    if ov.get("def") is not None:
        out["def"] = float(ov["def"])
    if ov.get("adf") is not None:
        out["adf"] = float(ov["adf"])
    return out


def _start_battle(conn):
    """推 StartBattle：本日曜日的世界BOSS 1 只（battle type=2 = Challenge）。

    2026-10-23：读战斗设置工具的世界BOSS覆盖（mob_overrides.json
    floors["worldboss:<role>"]["wb-<role>"]）。可改 role/lv/hp/spd/atk/
    def/adf；保存后下一场挑战生效，不需要重启服务器。
    """
    import battle as B
    role, atk, spd, name, hp = _boss_state(conn)
    ov = _boss_override(role)
    cfg = _apply_boss_override(role, atk, spd, hp, name, ov)
    role = cfg["role"]
    atk = cfg["atk"]
    spd = cfg["spd"]
    hp = cfg["hp"]
    hp_max = cfg["hp_max"]
    lv = cfg["lv"]
    name = cfg["name"]
    attrs = {}
    if cfg["def"] is not None:
        attrs[7] = cfg["def"]
    if cfg["adf"] is not None:
        attrs[9] = cfg["adf"]
    if ov.get("spd") is not None:
        attrs[10] = spd
    conn.state["battle_type"] = 2
    conn.state["challenge_battle"] = True
    conn.state["challenge_dmg"] = 0
    conn.state["challenge_boss"] = {"role": role, "name": name,
                                    "hp_before": hp, "hp_max": hp_max,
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
        "lv": lv,
        "spds": [spd],
        "hps": [float(hp)],
        "hp_override": True,          # 服务器血量账本直接按剩余 HP 起
        # 敌方普攻必须用该 BOSS 的 _commonAtk（24601 等）——用通用 9001 会
        # "Skill:(nm001_atk) doesn't preload" 卡演出（模型预载只含它自己的技能）。
        "atk": int(atk),
        "atk_list": [int(atk)],
        "enemy_art_rate": 0,          # 世界BOSS 只用普攻（技能演出后续再做）
        "cls": 0,
        # 2026-10-25 用户指定：按曜日换世界BOSS背景（月 b08 … 日 b14）
        "scene": boss_scene(_game_weekday()),
        "trigger_id": 0,
        # enemy_roles 直传：客户端不再按 mob_ids 克隆（否则场上两只）
        "client_mob_ids": [],
        "total_mob_ids": [int(role)],  # PreLoadRoleID：预载模型/技能/反击
        "enemy_roles": [_enemy_role_data(role, hp, hp_max, lv=lv,
                                         attrs=attrs)],
        # 七曜日世界BOSS 机制（battle.py 按 role 读 world_boss.PROFILES）
        "world_boss_role": int(role) if WB.is_boss_role(role) else 0,
        "world_boss_hp_max": float(hp_max),
        # 旧字段保留（部分测试/工具还在读）
        "monday_boss": int(role) == int(B.MONDAY_BOSS_ROLE),
        "monday_hp_max": float(hp_max),
    }
    # player_damage 优先读 spec["defs"]/["adfs"]（与 roles 同下标）。
    # ★ 2026-10-28：世界BOSS 基础 DEF/ADF = 0。只改 enemy_roles 不够——
    # player_damage 读不到 spec 的 defs/adfs 时才会回落 _mob_attrs（4587/1800）。
    if WB.is_boss_role(role):
        spec["defs"] = [float(cfg["def"] if cfg["def"] is not None else 0.0)]
        spec["adfs"] = [float(cfg["adf"] if cfg["adf"] is not None else 0.0)]
    else:
        if cfg["def"] is not None:
            spec["defs"] = [float(cfg["def"])]
        if cfg["adf"] is not None:
            spec["adfs"] = [float(cfg["adf"])]
    B.run_auto_battle(conn, spec)
    GS.log("> [レイド] 本日 BOSS %s（role %s / lv %s / spd %s）剩余 HP %s / %s"
           % (name, role, lv, spd, hp, hp_max)
           + ("　[战斗设置覆盖 %s]" % ov if ov else ""))


def on_battle_end(conn):
    """战斗结算收尾（battle.push_end_reward 调）：落账 + 推 786。"""
    st = _st(conn)
    raw_dmg = int(conn.state.pop("challenge_dmg", 0) or 0)
    boss = conn.state.pop("challenge_boss", None)
    conn.state.pop("challenge_battle", None)
    conn.state.pop("battle_type", None)
    # ★ 2026-10-26 用户："世界BOSS1000万的血能打出1200万分数"。
    #   累计伤害会超过 BOSS 剩余 HP（最后一击 overkill）。有效伤害必须
    #   夹到本场开战时的剩余 HP；分数 / ベストレコード / 成就计数都只算
    #   实际打掉的血量。原始伤害仅用于日志。
    hp_before = int((boss or {}).get("hp_before") or 0)
    dmg = raw_dmg
    if boss and hp_before > 0:
        dmg = min(raw_dmg, hp_before)
    # ③⁷⁹e：先推进 10 分钟周期。战斗跨过周期边界时，这场伤害算到**新周期**
    # （旧周期成绩已在 _tick 里结算完、进度已清零）。
    start_cycle = int((boss or {}).get("cycle") or _cycle_index())
    _tick(conn)
    _sync_best_day(st)
    # 2026-10-31：本场算「参加过」本周期（周期结算发シェア/ギルド档的条件）
    st["participated_cycle"] = _cycle_index()
    crossed = _cycle_index() != start_cycle
    if dmg > 0:
        # ③⁷⁹o：挑战分数 = 原始伤害 / 1000。客户端 GetChallengeTotalDamageText
        # 把分数按 ×1000 显示（td/10 = "万"，td/100000 = "億"）；不除的话
        # 一场 1000 万伤害的 BOSS 战会显示成 100.0 億（用户实报）。
        score = int(dmg) // SCORE_DIV
        # 进度条（シェア / ギルド）：本周期累计。离线单人：公会合计=个人累计。
        st["total"] = int(st.get("total") or 0) + score
        st["guild_total"] = int(st.get("guild_total") or 0) + score
        if SC.ONLINE_RULES:
            # 世界目标（シェア）= 全服玩家合计，写共享账本。
            _ledger_add(score)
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
    # 2026-10-28 用户第 3 条：撤退/败北后回面板时剩余挑战次数要跟着刷新
    # （786 只负责重开面板，次数显示读 784 的 free）。
    try:
        push_784(conn)
    except Exception:
        pass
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
    _dmg_txt = ("%s（有效 %s，overkill %s）"
                % (raw_dmg, dmg, raw_dmg - dmg)
                if dmg != raw_dmg else "%s" % dmg)
    GS.log("> [レイド] 一场结束：伤害 %s（累计 %s / 最高 %s / 第 %s 位 / BOSS 剩余 %s）奖励 %s"
           % (_dmg_txt, st.get("total"), st.get("best"),
              int(st.get("rank") or 0) + 1, st.get("boss_hp"), granted))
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
            # 2026-10-27 用户第 3 条：**世界BOSS 不允许 BC 购买追加次数**，
            # 每天只有 3 次免费。即使客户端仍发 paid=1 也一律拒绝，
            # 用 text 155「本日の挑戦回数が上限に達しました。」提示。
            conn.push(R.C_CHALLENGE, uint32=[[65535]], sint32=[[155]])
            GS.log("> [レイド] BC 追加挑战已禁用（每天仅 3 次免费），拒绝")
            return
        if int(st.get("free") or 0) <= 0:
            conn.push(R.C_CHALLENGE, uint32=[[65535]], sint32=[[155]])
            GS.log("> [レイド] 免费次数用尽，拒绝（无 BC 追加）")
            return
        st["free"] = int(st["free"]) - 1
        _start_battle(conn)
        # 2026-10-28 用户第 3 条（撤退不扣挑战次数）：次数是**出击瞬间**扣的，
        # 但面板上的数字只来自 784；以前这里不推 → 撤退/败北回面板仍显示旧
        # 次数（看起来像没扣）。出击后立刻补一条 784（free 已是扣后的值）。
        try:
            push_784(conn)
        except Exception:
            pass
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
