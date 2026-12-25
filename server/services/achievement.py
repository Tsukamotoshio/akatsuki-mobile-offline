"""成就（実績）的存储、同步和领奖。计数（什么时候达成）还在旧实现（legacy/achv.py，各模块的 bump / grant 调用，见模块说明）；
这里管：达成表、已领表、待播结果、InitData 同步、领奖。纯函数，改的是存档字典 s。

数据：手游 achievement 表（11035 + JAPAN 4217 行）：_rewardType / _rewardID / _rewardAmount（客户端 AchievementRewardType：
1 货币、2 物品、3 角色、5 等级（玩家经验）、6 体力；表里还有 73 行 7 型，客户端没有这个类型、giftbox 也是空的，当没有奖励）、
_rewardPoint（奖杯分）、_achvNotification（「報酬が受取可能です」通知文案）。旧实现读的是 PC 表导出的 achv_meta.json，
和手游表有 284 处奖励对不上（如 158003：PC 道具 ×1，手游 400 BC），所以奖励、分数、通知都改读手游表。
存档键（沿用旧实现）：achievements {成就 id: 达成时间}、achv_rewarded [已领的 id]、achv_pending [{t, id, v1, v2}]（没播给客户端的结果，不持久化）。
领奖（Reward 19）：必须已达成、有奖励、没领过（旧实现的安全审计）；发奖励要放得下：角色栏、背包（占格数增加的包不超容量，同邮件）；放不下
回错误码 3（RewardError），不记已领，奖励不丢。一键领取（RewardAll 20）逐个领，放不下的留着；训练评价特别賞（战斗训练左下角）要玩家手动领，
不进一键领取（旧实现 2026-11-01 用户定，由桥给出 id）。
InitData 分包：列表大了单帧会超过 16 位长度域，achieved / percentage 各自按 45000 字节切包，第一包带 point / reward，非最后一包带 More 标志 0x20；
flag 必须带 HasPoint 1 / HasAchieved 2 / HasPercentage 8（客户端逐位门控），有未领奖励再加 HasReward 4。
"""
import json

from . import bag as B
from . import currency as CUR
from .bag import Rules
from .mail import bag_fits
from .rewards import Rewards
from .role_instances import add_dupes, grant, slots_left

CURRENCY, ITEM, ROLE, LEVEL, ENERGY, GIFTBOX = 1, 2, 3, 5, 6, 7
REWARD_TYPES = (CURRENCY, ITEM, ROLE, LEVEL, ENERGY, GIFTBOX)
HAS_POINT, HAS_ACHIEVED, HAS_REWARD, HAS_PERCENTAGE, MORE = 1, 2, 4, 8, 0x20
GAINED, POINT_INCREASED = 1, 2                                  # Result 里的类型
PACKET_BYTES = 45000
SUCCESS, REWARD_ERROR = 0, 3
TRAINING_EVENT_CHAPTER, CARNIVAL = 6, 8


# 日間成就（_achvParent 911 基礎挑戦 / 913 ノーマル挑戦 / 915 上級挑戦，_achvExpire 1，每个业务日重置）。计数还在旧实现（achv.on_daily 的键），
# 旧实现的这几张表是 PC 版的：手游 9122 / 9140 / 9158 是「無限の塔を 5 / 10 / 15 回挑戦」，PC 的 9122 / 9140 是本组的总数成就、9158 是レイド；
# 手游的总数成就是 9123（基礎 10 個）、9141（ノーマル 8 個）、9160（三组合计 28 個）。门槛用手游表的 _checkCount。
# 这里给出 成就 → 计数键（按各自的说明文本对的）。
DAILY_GROUPS = (911, 913, 915)
DAILY_COUNTERS = {
    9110: "d_explore", 9111: "d_battle", 9112: "d_support", 9113: "d_char", 9114: "d_prof", 9115: "d_quartz", 9116: "d_airship",
    9117: "d_expedition", 9118: "d_event_exp", 9119: "d_quest", 9120: "d_shop", 9121: "d_ap", 9122: "d_tower",
    9130: "d_explore", 9131: "d_battle", 9132: "d_role_get", 9133: "d_named", 9134: "d_char", 9135: "d_airship", 9136: "d_expedition",
    9137: "d_tournament", 9138: "d_event_exp", 9139: "d_raid", 9140: "d_tower",
    9150: "d_material", 9151: "d_accessory", 9152: "d_cooking", 9153: "d_mira", 9154: "d_awaken",
    9155: "d_raid_damage", 9156: "d_raid_damage", 9157: "d_raid_damage", 9158: "d_tower"}
DAILY_META = {9123: (911,), 9141: (913,), 9160: (911, 913, 915)}       # 本组（各组）完成了几个（不算总数成就自己）
DAILY_NEED = {9111: 3}                  # 门槛和说明文本对不上的按文本：9111 表里 _checkCount 1，说明是「戦闘訓練 3回達成」（其余 28 条一致）

# 週間「レイドバトル挑戦」（_achvParent 923）：参加次数、一周的总伤害。
WEEKLY_RAID = {9230: "w_raid", 9232: "w_raid", 9234: "w_raid", 9235: "w_raid_damage", 9236: "w_raid_damage", 9237: "w_raid_damage",
               9238: "w_raid_damage", 9239: "w_raid_damage"}


# 旧实现算的其余进度，门槛是 PC 表的。週間、月間的和 POWER 里的手游改过，按手游表的 _checkCount；PERIOD_NEED 是表和说明文本对不上的，按文本。
# 其余的旧门槛和手游的说明文本一致（_checkCount 反而有几条填错，如 3443「罠を50回」是 1000），不动。
WEEK, MONTH = 2, 3                      # _achvExpire
POWER = (9508, 9536)                    # 「チーム総戦力 1800P / 6000P」；9508 在 PC 是用复活药
PERIOD_NEED = {9322: 50}


# 期限付き実績里按累计数达成的：
#   「イベントアイテムGET」（200091000）：累计获得的火のエレメント（bag.GAINED）；
#   「実績チャレンジ」（971）：毎日実績通算 N 回（achv_cum 的 cum_daily_done，日間成就每达成一个 +1，换日不清）；它的 Bonus UP 小 / 中 / 大三组条件是
#     「バッジ購入＆毎日実績通算 N 回」，_checkCount 都填 1，N 和 971 的同一档相同。バッジ原版要付费买，这里付费内容免费，不要バッジ。
EVENT_ITEM, CHALLENGE, BONUS_UP = 200091000, 971, (981, 991, 100000000)


class Refused(Exception):
    pass


def cumulative_needs(design):
    """{成就: (存档键, 里面的计数键, 门槛)}。"""
    groups = {}
    for i, r in sorted(design.table("achievement").items()):
        groups.setdefault(r.get("_achvParent"), []).append((i, r.get("_checkCount")))
    steps = groups.get(CHALLENGE, [])
    out = {i: (B.GAINED, str(B.COUNTED[0]), need) for i, need in groups.get(EVENT_ITEM, [])}
    out.update({i: ("achv_cum", "cum_daily_done", need) for i, need in steps})
    for group in BONUS_UP:
        out.update({i: ("achv_cum", "cum_daily_done", need) for (i, _), (_, need) in zip(groups.get(group, []), steps)})
    return out


def daily_ids(design):
    """日間成就的全部 id（换日时撤销）。"""
    return {i for i, r in design.table("achievement").items() if r.get("_achvParent") in DAILY_GROUPS}


def daily_progress(design, counts):
    """{成就: (当前, 门槛)}。counts：今天的计数 {键: 次数}。"""
    rows = design.table("achievement")
    need = {i: (DAILY_NEED.get(i) or rows[i]["_checkCount"]) if i in rows else 0 for i in (*DAILY_COUNTERS, *DAILY_META)}
    prog = {i: (int(counts.get(k) or 0), need[i]) for i, k in DAILY_COUNTERS.items() if need[i]}
    for meta, groups in DAILY_META.items():
        if need[meta]:
            done = sum(1 for i, (cur, n) in prog.items() if i in DAILY_COUNTERS and cur >= n and (rows.get(i) or {}).get("_achvParent") in groups)
            prog[meta] = (done, need[meta])
    return prog


def on_mobile(design, prog):
    """旧实现的进度 {成就: (当前, 门槛)} 换成手游的门槛；手游没有的成就去掉。"""
    rows, out = design.table("achievement"), {}
    for i, (cur, need) in prog.items():
        if i not in rows:
            continue
        if i in POWER:
            cur = prog[POWER[1]][0]
        if i in POWER or rows[i].get("_achvExpire") in (WEEK, MONTH):
            need = PERIOD_NEED.get(i) or rows[i]["_checkCount"]
        out[i] = (cur, need)
    return out


def weekly_raid_progress(design, counts):
    rows = design.table("achievement")
    return {i: (int(counts.get(k) or 0), rows[i]["_checkCount"]) for i, k in WEEKLY_RAID.items() if i in rows}


class Already(Refused):
    pass


def reward_of(design, aid):
    """(类型, id, 数量)；没有奖励给 None。"""
    row = design.row("achievement", aid)
    if row and row["_rewardType"] in REWARD_TYPES and row["_rewardAmount"] > 0:
        if row["_rewardType"] == GIFTBOX and not any((design.row("giftbox", row["_rewardID"]) or {}).get("_typeData") or []):
            return None                                             # 礼盒不存在或是空的
        return row["_rewardType"], row["_rewardID"], row["_rewardAmount"]
    return None


def manual_ids(design):
    """不进一键领取的成就：训练评价特别賞（_achvType 6，战斗训练左下角，要玩家手动领；旧实现 2026-11-01 用户定）、フェスティバル的任务（在它自己的面板领）。"""
    return {i for i, r in design.table("achievement").items() if r["_achvType"] in (TRAINING_EVENT_CHAPTER, CARNIVAL) and reward_of(design, i)}


def point_of(design, aid):
    return int((design.row("achievement", aid) or {}).get("_rewardPoint") or 0)


def notification_of(design, aid):
    return int((design.row("achievement", aid) or {}).get("_achvNotification") or 0)


def total_point(design, s):
    return sum(point_of(design, int(k)) for k in s.get("achievements") or {})


def unclaimed(design, s):
    done = {int(x) for x in s.get("achv_rewarded") or []}
    return [int(k) for k in s.get("achievements") or {} if int(k) not in done and reward_of(design, int(k))]


def init_packets(design, s, progress):
    """InitData 的各包（字典列表）。progress {成就 id: (当前, 需要)} 是还没达成的进度（旧实现的计数）。"""
    done = {int(k): int(v) for k, v in (s.get("achievements") or {}).items() if design.row("achievement", int(k))}      # 手游表里没有的（旧实现按 PC 表授予的）不发
    achieved = [{"id": k, "time": v} for k, v in done.items()]
    percentage = [{"id": k, "per": 100} for k in done]
    for aid, (cur, need) in progress.items():
        if aid not in done and need and cur > 0 and min(99, cur * 100 // need) > 0:
            percentage.append({"id": aid, "per": min(99, cur * 100 // need)})
    packets = [{"flag": HAS_ACHIEVED, "achieved": c} for c in _split(achieved)]
    packets += [{"flag": HAS_PERCENTAGE, "percentage": c} for c in _split(percentage)]
    packets = packets or [{"flag": 0}]
    packets[0]["flag"] |= HAS_POINT
    packets[0]["point"] = total_point(design, s)
    rewards = unclaimed(design, s)
    if rewards:
        packets[0]["flag"] |= HAS_REWARD
        packets[0]["reward"] = rewards
    return [{"flag": p["flag"] | (MORE if i < len(packets) - 1 else 0), "point": int(p.get("point") or 0), "achieved": p.get("achieved") or [],
             "reward": p.get("reward") or [], "percentage": p.get("percentage") or [], "expiration": []} for i, p in enumerate(packets)]


def _split(items):
    chunks, cur, size = [], [], 0
    for it in items:
        n = len(json.dumps(it, separators=(",", ":")).encode("utf-8")) + 1
        if cur and size + n > PACKET_BYTES:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += n
    return chunks + ([cur] if cur else [])


def poll(s):
    """没播的结果 → Result 的 JSON 文本；没有给 None。清空队列。"""
    pend = s.get("achv_pending") or []
    if not pend:
        return None
    s["achv_pending"] = []
    return json.dumps([{"type": int(p.get("t", GAINED)), "data": {"id": int(p["id"]), "v1": int(p.get("v1") or 0), "v2": int(p.get("v2") or 0)}}
                       for p in pend if isinstance(p, dict)], separators=(",", ":"))


def claim(design, s, aid, rewards=None):
    """领一个。返回 {"aid", "changes", "updates", "gave_roles", "new_roles", "level", "energy"}（level / energy 是要旧实现去加的）；不行抛 Refused。
    已经领过的抛 Already（客户端显示可领而服务器已记已领时，回成功让它刷新，同邮件）。"""
    if aid in {int(x) for x in s.get("achv_rewarded") or []}:
        raise Already("已经领过")
    if str(aid) not in (s.get("achievements") or {}):
        raise Refused("没达成")
    reward = reward_of(design, aid)
    if reward is None:
        raise Refused("没有奖励")
    kind, rid, amount = reward
    got = {"currency": {}, "items": {}, "roles": {}}
    out = {"aid": aid, "changes": [], "updates": [], "gave_roles": False, "new_roles": [], "level": 0, "energy": None}
    if kind == CURRENCY:
        got["currency"][rid] = amount
    elif kind == ITEM:
        got["items"][rid] = amount
    elif kind == ROLE:
        got["roles"][rid] = amount
    elif kind == GIFTBOX:
        got = (rewards or Rewards(design.table("giftbox"), design.table("itemdrop"))).resolve(rid, force=1) or got
    elif kind == LEVEL:
        out["level"] = amount
    elif kind == ENERGY:
        out["energy"] = (rid, amount)
    equipped = B.equipped_slots(s.get("orbments"))
    if sum(got["roles"].values()) > slots_left(s):
        raise Refused("角色栏放不下")
    if got["items"] and not bag_fits(design, s, got["items"], equipped):
        raise Refused("背包放不下")
    for t, n in sorted(got["currency"].items()):
        out["updates"] += CUR.grant(s, t, n)[1]
    for iid, n in sorted(got["items"].items()):
        out["changes"] += B.grant(s, Rules(design), iid, n, False, None, equipped)
    for r, n in sorted(got["roles"].items()):
        if grant(s, r) == "new":
            out["new_roles"].append(r)
            n -= 1
        if n > 0:
            add_dupes(s, r, n)
        out["gave_roles"] = True
    s.setdefault("achv_rewarded", []).append(aid)
    return out


def claim_all(design, s, skip=(), rewards=None):
    """一键领取。返回 ([领成功的 id], [各个领取结果], 是否有没领成的（放不下；手动的不算）)。"""
    done, results, failed = [], [], False
    for aid in unclaimed(design, s):
        if aid in skip:
            continue
        try:
            results.append(claim(design, s, aid, rewards))
        except Refused:
            failed = True
            continue
        done.append(aid)
    return done, results, failed
