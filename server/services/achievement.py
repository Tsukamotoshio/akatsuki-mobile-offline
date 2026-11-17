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
from .role_instances import add_dupes, grant, slots_left

CURRENCY, ITEM, ROLE, LEVEL, ENERGY = 1, 2, 3, 5, 6
REWARD_TYPES = (CURRENCY, ITEM, ROLE, LEVEL, ENERGY)
HAS_POINT, HAS_ACHIEVED, HAS_REWARD, HAS_PERCENTAGE, MORE = 1, 2, 4, 8, 0x20
GAINED, POINT_INCREASED = 1, 2                                  # Result 里的类型
PACKET_BYTES = 45000
SUCCESS, REWARD_ERROR = 0, 3


class Refused(Exception):
    pass


def reward_of(design, aid):
    """(类型, id, 数量)；没有奖励给 None。"""
    row = design.row("achievement", aid)
    if row and row["_rewardType"] in REWARD_TYPES and row["_rewardAmount"] > 0:
        return row["_rewardType"], row["_rewardID"], row["_rewardAmount"]
    return None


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


def claim(design, s, aid):
    """领一个。返回 {"aid", "changes", "updates", "gave_roles", "new_roles", "level", "energy"}（level / energy 是要旧实现去加的）；不行抛 Refused。"""
    if aid in {int(x) for x in s.get("achv_rewarded") or []} or str(aid) not in (s.get("achievements") or {}):
        raise Refused("没达成或已经领过")
    reward = reward_of(design, aid)
    if reward is None:
        raise Refused("没有奖励")
    kind, rid, amount = reward
    out = {"aid": aid, "changes": [], "updates": [], "gave_roles": False, "new_roles": [], "level": 0, "energy": None}
    equipped = B.equipped_slots(s.get("orbments"))
    if kind == ROLE and amount > slots_left(s):
        raise Refused("角色栏放不下")
    if kind == ITEM and not bag_fits(design, s, {rid: amount}, equipped):
        raise Refused("背包放不下")
    if kind == CURRENCY:
        out["updates"] = CUR.grant(s, rid, amount)[1]
    elif kind == ITEM:
        out["changes"] = B.grant(s, Rules(design), rid, amount, False, None, equipped)
    elif kind == ROLE:
        n = amount
        if grant(s, rid) == "new":
            out["new_roles"].append(rid)
            n -= 1
        if n > 0:
            add_dupes(s, rid, n)
        out["gave_roles"] = True
    elif kind == LEVEL:
        out["level"] = amount
    elif kind == ENERGY:
        out["energy"] = (rid, amount)
    s.setdefault("achv_rewarded", []).append(aid)
    return out


def claim_all(design, s, skip=()):
    """一键领取。返回 ([领成功的 id], [各个领取结果])。"""
    done, results = [], []
    for aid in unclaimed(design, s):
        if aid in skip:
            continue
        try:
            results.append(claim(design, s, aid))
        except Refused:
            continue
        done.append(aid)
    return done, results
