"""放置ボーナス（PlayerOfflineReward）。纯函数，改的是存档字典 s。

规则（游戏内说明，文本 2002109；客户端 OfflineRewardUtil）：
  - 每天 06:00 起每过 1 小时多一份，最多 12 份，18:00 以后能一次领齐；第二天 06:00 重置。
  - 一般和高級各一份。高級的没领完，下次登录时寄到信箱（文本 200020496、200020497）。
  - 第 i 小时（从 0 数）的内容是礼盒 FREE_GIFT / HIGH_GIFT + i × 5 + 1…5（OfflineRewardDefine），表里都有。
  - 高級要当天花 300 有償 BC 买（商城第 200001 号 GOODS，services/mall 买的时候调 unlock），买了管到第二天 06:00；当天已经到点的份也能领。
    有償 BC 在商城的充值页点一下就有。
  - 日服最终版关掉了入口，客户端的开关由 design/system_switch.py 补上。
自定的：背包放不下时整份寄到信箱，信箱也满了就领不了。

存档键 offline_reward：{"day": 业务日, "free": [领过的], "high": [领过的], "paid": 买高級的时间戳（没买是 0）, "owed": [还没寄出的邮件]}。
"""
import json
from datetime import timedelta

from ..core.clock import business_day
from . import bag as B
from . import currency as CUR
from .mail import bag_fits, full
from .rewards import Rewards

KEY = "offline_reward"
HOURS, HOUR, DAY_START, DAY = 12, 3600, 6, 24
FREE_GIFT, HIGH_GIFT, SLOTS = 200500000, 200500060, 5
ALL = -1
GOODS = 200001
SUBJECT, CONTENT, SENDER = 200020496, 200020497, "運営チーム"
FULL_BAG = "所持品がいっぱいのため、放置ボーナスをメールでお送りします。"


class Refused(Exception):
    pass


def elapsed(now):
    """从今天 06:00 过了多少秒。now 带时区（日本时间）。"""
    return int(((now - timedelta(hours=DAY_START)) - (now - timedelta(hours=DAY_START)).replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds())


def gifts(design, high, i):
    first = (HIGH_GIFT if high else FREE_GIFT) + i * SLOTS + 1
    return [gid for gid in range(first, first + SLOTS) if any((design.row("giftbox", gid) or {}).get("_typeData") or ())]


def contents(design, ids):
    """这些礼盒合起来的 ({货币: 数}, {物品: 数})。"""
    rewards, money, items = Rewards(design.table("giftbox"), design.table("itemdrop")), {}, {}
    for gid in ids:
        got = rewards.resolve(gid, force=1)
        for out, part in ((money, got["currency"]), (items, got["items"])):
            for key, n in part.items():
                out[key] = out.get(key, 0) + n
    return money, items


def _mail(design, uid, subject, content, ids):
    money, items = contents(design, ids)
    return {"uid": uid, "format": 1, "read": False, "subject": subject, "sender": SENDER, "content": content, "giftbox": 0,
            "items": {str(i): n for i, n in items.items()}, "currencies": {str(t): n for t, n in money.items()}}


def roll(design, s, now):
    """今天的状态（在 s 里）；换了一天时，上次登录那天买了却没领完的高級记成欠寄的邮件。"""
    today = business_day(now).isoformat()
    st = s.setdefault(KEY, {"day": "", "free": [], "high": [], "paid": 0, "owed": []})
    st.setdefault("paid", 0)                                    # 高級一直免费的时候存下的
    if st["day"] != today:
        left = [i for i in range(HOURS) if i not in st["high"]] if st["paid"] else []
        if left:
            text = lambda i: design.row("text_jp", i)["_text"]
            st["owed"].append(_mail(design, "offline-high-" + st["day"], text(SUBJECT), text(CONTENT), [gid for i in left for gid in gifts(design, True, i)]))
        st.update(day=today, free=[], high=[], paid=0)
    return st


def unlock(st, now):
    """买了今天的高級。"""
    st["paid"] = int(now.timestamp())


def receive(design, s, st, now, index):
    """领第 index 份（ALL 是全部）。返回 {"free": {礼盒: 1}, "high": …, "changes": 背包变化, "updates": 货币更新, "mailed": 寄出去了没有}。"""
    ready = min(HOURS, elapsed(now) // HOUR)
    due = {kind: [i for i in range(ready) if i not in st[kind] and index in (i, ALL)] for kind in ("free", "high") if kind == "free" or st["paid"]}
    ids = {kind: [gid for i in due.get(kind, ()) for gid in gifts(design, kind == "high", i)] for kind in ("free", "high")}
    boxes = ids["free"] + ids["high"]
    if not boxes:
        raise Refused("没有能领的 %s" % index)
    money, items = contents(design, boxes)
    equipped, changes, updates = B.equipped_slots(s.get("orbments")), [], []
    fits = bag_fits(design, s, items, equipped)
    if fits:
        for t, n in sorted(money.items()):
            updates += CUR.grant(s, t, n)[1]
        for iid, n in sorted(items.items()):
            changes += B.grant(s, B.Rules(design), iid, n, False, None, equipped)
    elif full(s):
        raise Refused("背包和信箱都满了")
    else:
        done = len(st["free"]) + len(st["high"])
        s.setdefault("mails", []).append({**_mail(design, "offline-%s-%d" % (st["day"], done), design.row("text_jp", 2002101)["_text"], FULL_BAG, boxes), "ts": int(now.timestamp())})
    for kind in due:
        st[kind] += due[kind]
    return {**{kind: dict.fromkeys(ids[kind], 1) for kind in ids}, "changes": changes, "updates": updates, "mailed": not fits}


def _status(st):
    """客户端查第 i 份用的键是 i + 1（IsFreeCollected），请求里的 i 从 0 数。"""
    return {kind + "_reward_status": {str(i + 1): True for i in st[kind]} for kind in ("free", "high")}


def sync_json(st, now):
    """OfflineRewardSyncData。high_time_stamp 不是 0 就是买了高級。"""
    past = elapsed(now)
    return json.dumps({"offline_time_acc": past, "high_time_stamp": st["paid"], **_status(st), "reward_period_hours": HOURS, "total_high_period_day": 1,
                       "reset_remain_time": DAY * HOUR - past}, separators=(",", ":"))


def grant_json(st):
    """OfflineRewardHighGrantData。"""
    return json.dumps({"high_time_stamp": st["paid"]}, separators=(",", ":"))


def receive_json(st, index, got):
    """OfflineRewardReceiveData。"""
    return json.dumps({**_status(st), "free_gift_dict": got["free"], "high_gift_dict": got["high"], "reward_index": index}, separators=(",", ":"))
