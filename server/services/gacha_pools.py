"""扭蛋的卡池清单和客户端要的同步数据：有哪些卡池能抽、已解锁什么、各池已抽多少、抽过谁。纯函数，不改存档
（抽卡本身、箱子重置等在别处）。抽取概率见 services/gacha。

数据：gacha_box 表一行一个卡池。_gachaType 1 故事池 / 2 常驻和活动池 / 3 友情支援池；_startTime / _endTime 是 JST 的 yyyymmddhhmm；
_unlockNotify 是解锁用的触发器（只有「某任务已完成」这一种条件）；_boxLimited 是 BOX 池的总份数（客户端显示「剩余 / 总数」）；
_lastOne 是抽空后的奖励，resetCost 是花钱重置的价格。
有效池 = 时间窗内的池里：
  - 窗口在 2030 年之前就结束的是限定池（日服最后几期的 30464 – 30471），只有排期配置里选中的、收登录奖励的券的才开（services/schedule.is_active），
    开了就不再看原来的时间窗（早就过期了）；其余结束时间都是 2030 年以后，算常驻，看时间窗；
  - 有解锁触发器的（故事池 12 – 15）要条件满足；
  - 没有 lastOne、不能重置、份数有限的 BOX 池（教学池 1、六月限定 BOX 30464）抽满就不再给——客户端不再显示；
    有 lastOne 或能重置的抽空后留着（还要领最后一个奖或重置），最后一个奖领了就不再给。
存档键（沿用旧实现）：gacha_daily（今天用过每日特价的池）、gacha_draws {池: 已抽次数}、gacha_role_draws {池: {角色: 次数}}、gacha_box_season {池: 抽的是哪一期的箱子}（客户端的「残り N/总数」跨登录保持）、quests（解锁条件读它）。
客户端 JSON 键（GachaDatas / TimesRecord 的 JsonProperty，从元数据读出）：unlock、ever、box_limited、unlock_box、daily_gacha、progress_times、
times_record_list。progress_times 和 box_limited 是 {整数: 整数} 字典，空也要给 {} （给成 [] 客户端解析失败，界面只有背景）。
"""
import json

from . import schedule
from . import trigger as TR
from .role_data import owned_roles

LIMITED_BEFORE = "203001010000"
STORY, NORMAL, FRIEND = 1, 2, 3
BOX, PROBABILITY = 0, 1


class QuestView:
    """条件只有「任务已完成」；别的条件列了说明表变了，抛异常别悄悄给假。"""

    def __init__(self, s):
        self.quests = s.get("quests") or {}

    def quest(self, qid):
        q = self.quests.get(str(qid))
        return {"status": int(q.get("status") or 0), "completed_step": int(q.get("completed_step") or 0),
                "pending_step": int(q.get("pending_step") or 0)} if q else None

    def quest_closed(self, qid):
        return False

    def __getattr__(self, name):
        raise NotImplementedError("卡池解锁条件里出现了任务以外的条件：%s" % name)


def unlocked(design, s, trigger_id):
    return not trigger_id or TR.check(design, trigger_id, QuestView(s))


def is_limited(box):
    return box["_endTime"] < LIMITED_BEFORE


def drawn(s, box_id):
    return int((s.get("gacha_draws") or {}).get(str(box_id)) or 0)


def _drained(box, s):
    if box["_lastOne"] and box["_id"] in (s.get("gacha_last_one") or []):               # 最后一个奖励领过了：这箱到此为止
        return True
    return box["_boxLimited"] > 0 and not box["_lastOne"] and not box["resetCost"] and drawn(s, box["_id"]) >= box["_boxLimited"]


BOX_RECORDS = ("gacha_draws", "gacha_role_draws", "gacha_box_taken", "gacha_last_one", "gacha_box_season")


def stale_boxes(design, s, day):
    """该清掉抽取记录的限定 BOX 池：已经关了的（以后再开放是新的一箱，原版复刻也是另开一个池），有次数却没有箱子记录的（还不是 BOX 时抽的），
    和按月换箱的池里上一期的（schedule.gacha_season）。"""
    out = []
    for key in (s.get("gacha_draws") or {}):
        box = design.row("gacha_box", int(key))
        if box and box["_boxType"] == BOX and is_limited(box) and (
                not schedule.is_active(design, "gacha_limited", int(key), day) or key not in (s.get("gacha_box_taken") or {})
                or (s.get("gacha_box_season") or {}).get(key) != schedule.gacha_season(key, day)):
            out.append(int(key))
    return out


def forget(s, box_id):
    """清掉一个 BOX 池的抽取记录（重置，或换新的一箱）。"""
    for key in BOX_RECORDS:
        if isinstance(s.get(key), list):
            s[key] = [i for i in s[key] if i != box_id]
        else:
            (s.get(key) or {}).pop(str(box_id), None)


def valid_ids(design, s, now, day):
    """现在能打开的卡池 id（排好序）。now：JST 的 yyyymmddhhmm 字符串；day：业务日，限定池看排期配置。"""
    out = []
    for box_id, box in design.table("gacha_box").items():
        if is_limited(box):
            if not schedule.is_active(design, "gacha_limited", box_id, day):          # 选中的限定池不看原来的时间窗（早已过期）
                continue
        elif not box["_startTime"] <= now <= box["_endTime"]:
            continue
        if not unlocked(design, s, box["_unlockNotify"]) or _drained(box, s):
            continue
        out.append(box_id)
    return sorted(out)


def unlocked_boxes(design, s):
    """已解锁的有条件的池（GachaDatas.unlock_box）。"""
    return sorted(i for i, box in design.table("gacha_box").items() if box["_unlockNotify"] and unlocked(design, s, box["_unlockNotify"]))


def unlocked_rows(design, s):
    """已解锁的 gacha 行（_gachaLocked 的行，条件同上；GachaDatas.unlock）。"""
    return sorted(i for i, row in design.table("gacha").items() if row["_gachaLocked"] and unlocked(design, s, row["_unlockNotify"]))


def data_json(design, s):
    """12 的应答：GachaDatas。ever = 抽到过的角色；没有单独的记录，先用现有角色近似（抽到又被吃掉的角色会漏）。"""
    limited = {str(i): n for i, n in sorted(((int(k), int(v)) for k, v in (s.get("gacha_draws") or {}).items()), key=lambda x: x[0]) if n > 0}
    return json.dumps({"unlock": unlocked_rows(design, s), "ever": sorted(int(r) for r in owned_roles(s)),
                       "box_limited": limited, "unlock_box": unlocked_boxes(design, s), "daily_gacha": sorted(s.get("gacha_daily") or []), "progress_times": {}},
                      separators=(",", ":"))


def history_json(design, s):
    """3 的应答：GachaBoxDic。客户端只读每个池里每个角色的 role_id / amount；gacha_id 层用 0 号占位。
    只给 BOX 池的：客户端拿「表里的份数 − 抽过的次数」当剩余，概率池里每个角色的份数都填 1，给了的话抽到过两次的角色会从一览里消失、
    总数不够时十连也锁住（客户端自己抽完后也只记 BOX 池的）。"""
    boxes = {}
    for box_id, roles in (s.get("gacha_role_draws") or {}).items():
        if (design.row("gacha_box", int(box_id)) or {}).get("_boxType") != BOX:
            continue
        rows = {str(r): {"role_id": int(r), "amount": int(n)} for r, n in (roles or {}).items() if int(n) > 0}
        if rows:
            boxes[str(box_id)] = {"gacha_id": {"0": {"total": sum(v["amount"] for v in rows.values()), "role_id": rows}}}
    return json.dumps({"box_id": boxes}, separators=(",", ":"))


def times_record_json(s):
    """25 的应答：每个池抽过多少次。"""
    return json.dumps({"times_record_list": {str(k): {"times": int(v)} for k, v in sorted((s.get("gacha_draws") or {}).items()) if int(v) > 0}},
                      separators=(",", ":"))
