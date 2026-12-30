"""登录奖励（PlayerLoginBonus）：累计登录的天数、每天一次领取。纯函数，改的是存档字典 s（键 login_bonus）。

数据：login_bonus 表（组 + 第几天 → _mail），mail 表（_mail → _gift 礼盒）。手游表里有数据的组是 2（累计登录，2016 天）和一些活动组；
客户端登录奖励界面的 prefab 只显示 _displayMethods 里的 2 / 8 / 67 / 65（旧实现实测），所以开放的是这四个里表里有数据的组：手游只有 2
（PC 版的「每月 28 天」组 8 手游表里没有，不开）。其余活动组（90 起）没有界面入口，不开放。
领取：邮件模板的文本是「累計ログインボーナスの報酬として、以下のアイテムをお贈りします」，所以奖励是发一封带礼盒的邮件
（旧实现直接发进背包；邮件有容量检查、放不下不丢，所以改成邮件）。uid 是 login-<组>-<天>，同一天重复请求不会发第二封。信箱满 100 封（客户端 IsMailFull）时领取失败、不标已领，清出空位后再领。
天数：日界线是 JST 06:00（core/clock.business_day）；新的一天第一次同步 / 领取时每个组 +1 天（封顶最后一天）；领完当天没领的第二天
照样 +1（天数是登录天数、不是领取天数）。存档格式沿用旧实现：{"cycle": 业务日序号（距 1970-01-01 的天数）, "groups": {"2": {"day": n, "checked": 已领到第几天}}}。
同步 JSON（SyncReq 应答）：group_data [{group, day_count, duration_s, duration_e, reward_day, checked, count_per_page 28, cycle}]、
l_checked 这次登录看过新手奖励横幅没有、active 1（0 时客户端把登录奖励当没开）、second（到下次重置的秒数）。
"""
import json
from datetime import date

from ..core.clock import DAY_START, business_day
from .mail import MAILBOX_CAP

DISPLAY = (2, 8, 67, 65)
PAGE = 28
DAY = 86400
SUBJECT = "累計ログインボーナス"
CONTENT = "累計ログインボーナスの報酬として、以下のアイテムをお贈りします。"
SENDER = "運営チーム"
EPOCH = date(1970, 1, 1)


def groups(design):
    present = {r["_group"] for r in design.table("login_bonus").values()}
    return [g for g in DISPLAY if g in present]


def final_day(design, group):
    return max((r["_day"] for r in design.table("login_bonus").values() if r["_group"] == group), default=1)


def cycle_of(now):
    return (business_day(now) - EPOCH).days


def start_epoch(cycle):
    """这个业务日开始的 epoch 秒（JST 06:00）。"""
    return cycle * DAY - 9 * 3600 + int(DAY_START.total_seconds())


def roll(design, s, now):
    """新的一天每个组 +1 天。返回登录奖励账本。"""
    book = s.setdefault("login_bonus", {})
    if not isinstance(book.get("groups"), dict):
        book["groups"] = {}
    cycle = cycle_of(now)
    advance = bool(book.get("cycle")) and int(book["cycle"]) != cycle
    for g in groups(design):
        rec = book["groups"].get(str(g))
        if rec is None or int(rec.get("day") or 0) <= 0:               # 新开的组 / 坏数据：从第 1 天开始，同一轮不再 +1
            book["groups"][str(g)] = {"day": 1, "checked": 0}
            continue
        rec.setdefault("checked", 0)
        if advance:
            rec["day"] = min(final_day(design, g), int(rec["day"]) + 1)
    book["cycle"] = cycle
    return book


def sync_json(design, s, now, seen=False):
    """seen：这次登录里新手奖励的横幅看过了（"l_checked" 为 0 时客户端每次回到街区都弹一次）。"""
    book = roll(design, s, now)
    start = int(start_epoch(book["cycle"]))
    out = []
    for g in groups(design):
        rec = book["groups"][str(g)]
        day = max(1, int(rec["day"]))
        out.append({"group": g, "day_count": day, "duration_s": start, "duration_e": start + DAY, "reward_day": day,
                    "checked": int(int(rec.get("checked") or 0) == day), "count_per_page": PAGE, "cycle": 0})
    remain = start + DAY - int(now.timestamp())
    return json.dumps({"group_data": out, "l_checked": int(seen), "active": 1, "second": remain}, ensure_ascii=False)


def check(design, s, group, now):
    """领取 group 当天的奖励（发一封邮件）。返回 True / False（组不存在、当天没有数据）；已经领过也返回 True，不重发。"""
    book = roll(design, s, now)
    rec = book["groups"].get(str(group))
    if rec is None:
        return False
    day = max(1, int(rec["day"]))
    if int(rec.get("checked") or 0) == day:
        return True
    row = next((r for r in design.table("login_bonus").values() if r["_group"] == group and r["_day"] == day), None)
    gift = (design.row("mail", row["_mail"]) or {}).get("_gift") if row else 0
    if not gift:
        return False
    uid = "login-%d-%d" % (group, day)
    mails = s.setdefault("mails", [])
    if not any(m.get("uid") == uid for m in mails):
        if len(mails) >= MAILBOX_CAP:
            return False                                              # 信箱满了：不领、不标已领，清出空位后下次再领，奖励不丢
        mails.append({"uid": uid, "format": 1, "read": False, "ts": int(now.timestamp()), "subject": SUBJECT, "sender": SENDER,
                      "content": CONTENT, "giftbox": gift})
    rec["checked"] = day
    return True
