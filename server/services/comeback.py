"""回归活动（カムバック）：离开满 AWAY 天再登录的账号，开放最近一期的回归关卡、给入场券，之后 7 个登录日各收一封回归奖励邮件。纯函数，改的是存档字典 s。

原版数据里有的：回归关卡（training_event 的 EVENT 这一期，12 天每天多开一关，外加 5 选 1 的角色关），7 天的回归奖励（login_bonus 组 101），奖励里的交换券在交換屋换角色。
数据里没有的（自定）：离开几天算回归（AWAY，用户定）；入场券怎么发（表里没有来源，登录时直接放进背包）；三期里只用最近的一期。
入场券 TICKET：第 n 天的关要正好持有 13 − n 张，进一次扣一张，所以每次回归补到 12 张。选择券 CHOICE：角色关要持有它，说明写着「クリアすると他のキャラ獲得ステージが消えます」，打赢一个就收走。
开放多久照这一期原来的天数，从登录那天算起；期间关卡的开放判断在 training_event.open_rows。再次离开满 AWAY 天是新的一次：通关和次数记录清掉重来。
存档键 comeback：{"since": 回归那天（业务日）, "mails": 寄了几天的奖励}。
"""
from datetime import date

from . import bag as B
from . import mail
from . import training_event as TE
from .training_event import COMEBACK as KEY, COMEBACK_EVENT as EVENT

AWAY = 14
TICKET, CHOICE = 8032, 8033
GIVEN = {TICKET: 12, CHOICE: 1}
BONUS = 101
SENDER = "運営チーム"
KEYS = (KEY, "mails", TE.CLEARED, "qb_entrance", *B.STORE)


def is_back(day, previous):
    return bool(previous) and (date.fromisoformat(day) - date.fromisoformat(previous)).days >= AWAY


def start(design, s, day):
    """新的一次回归。返回背包变化。"""
    event = TE.catalog(design).activities.get(EVENT)
    s[KEY] = {"since": day, "mails": 0}
    if not event:
        return []
    for key in (TE.CLEARED, "qb_entrance"):
        s[key] = {te: n for te, n in (s.get(key) or {}).items() if int(te) not in event["rows"]}
    changes, equipped = [], B.equipped_slots(s.get("orbments"))
    for item, n in GIVEN.items():
        if (short := n - B.count(s, item)) > 0:
            changes += B.grant(s, B.Rules(design), item, short, False, None, equipped)
    return changes


def bonus(design, s, ts):
    """这个登录日的回归奖励邮件。信箱满了就不寄、不算这一天，下个登录日再寄。返回寄了没有。"""
    back = s.get(KEY)
    rows = {r["_day"]: r["_mail"] for r in design.table("login_bonus").values() if r["_group"] == BONUS} if back else {}
    m = design.row("mail", rows.get(back["mails"] + 1, 0)) if back else None
    if not m or mail.full(s):
        return False
    text = lambda i: (design.row("text_jp", i) or {}).get("_text") or ""
    back = s[KEY] = {**back, "mails": back["mails"] + 1}
    s.setdefault("mails", []).append({"uid": "comeback-%s-%d" % (back["since"], back["mails"]), "format": 1, "read": False, "ts": int(ts), "sender": SENDER,
                                      "subject": text(m["_subject"]), "content": text(m["_content"]), "giftbox": m["_gift"]})
    return True


def chosen(design, s, te):
    """打赢的是角色关：收走选择券，别的角色关跟着消失。返回背包变化。"""
    row = TE.stage(design, te)
    need = design.row("trigger", row["_cTrigger"]) if row and row["_cTrigger"] else None
    if not need or need["_cItem1Id"] != CHOICE:
        return []
    return B.take(s, CHOICE, B.count(s, CHOICE))[1]
