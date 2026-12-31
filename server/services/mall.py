"""商城（PlayerMall）：有哪些商品现在能买、买一件。纯函数，改的是存档字典 s；校验全过才改（抛 Refused 时 s 没动，只有货币读取会补 0 的默认项）。

数据：mall 表（+ JAPAN）一行一个商品：_tab 页签、_start_time / _end_time（yyyymmddhhmm，_time_zone 是时区小时数，空 = 没有这一端）、_times_limited 限购次数（0 不限）、
_reset_type 限购次数的重置周期、_goods_box 内容（giftbox）、_currency_type 付什么（0 现金、1 BC、2 有偿 BC、16 米拉；别的种类按货币表）、_price、_trigger_id 出现条件（触发器）、_holding_time。
客户端自己有这张表，服务器只告诉它「哪些商品现在有、已经买了几次」（同步 257：{"goods_dic": {行 id: {id, buy_times, handle_order, time_limit_starting_time}}}）。
规则：
  - 有效 = 现在在时间窗内（日服最后几期的限时商品早就过期，不出现）+ 触发器条件满足（没有条件就一直有）。条件里用到服务器没有的状态（平台号、能量）当不满足。
  - 付费：现金（0）标价的商品点一下直接获得，不扣任何东西（用户定，03 文档「付费功能免费」；现有数据里没有这样的行）。其余照扣：BC 先花无偿再花有偿，
    有偿 BC（2）标价的只花有偿部分（有偿不够就买不了，客户端提示去充值；有偿 BC 靠商城的充值页得到，2026-11-24 用户定恢复有偿 / 无偿分开记账）；米拉、七曜石、友情点……都是玩出来的，照扣。
  - 限购：已买次数按 _reset_type 重置——100 每个业务日、301 每周（周四 06:00）；其余（0 一次性限购，302、305 限时商品）不重置。
    重置周期的对应是推断（表里的商品名「日替わり」「週替り」对得上，客户端不读这一列），做的时候没有别的依据。
  - 一次买 times 份（客户端只发 1），不能超过限购剩余；放得下才买（背包容量、角色栏同邮件）。
  - _holding_time（リクルートパック 120）：客户端按 time_limit_starting_time 倒计时，这里记第一次出现的时间（存档键 mall_start），不另外让商品过期（单位没查到）。
  - _bonus_mail_id 表里全是 0，不处理。
高級放置ボーナス（offline_reward.GOODS，内容栏是空的）：买的是当天的领取资格，当天买过就不再卖。
BC 充值行（现金标价、_registration_id 是 local.bc.…，design/mall_charge.py 补的）：点一下得到有偿 BC（本金）和无偿 BC（附送），不扣钱（用户定）。
大乱闘VIPパス（同一个脚本补的，_registration_id 是 local.brawl.<周>）：现金标价所以免费，只在大乱闘轮到那一周时有效。
初回チャージ特典：第一次充值寄 1005 号邮件（★5 シェラザード（水着）、自動訓練チケット ×20、APチャージⅢ ×5），只算 BC 充值行（横幅写着「BC購入のみが対象」）。
规则在客户端的奖励表 incentive_table（id 1，purchase 1，mailID 1005）；没领过时，客户端每天第一次登录弹它的横幅（ShowPanelPandora，41002 做完以后）；同时打开商城是原版每天都有的，和领没领过无关。信箱满了就不寄，下次充值再寄。
存档键：mall_bought {商品行: [周期号, 已买份数]}、mall_start {商品行: 第一次出现的时间戳}、first_charge 寄出首充奖励的时间戳。
错误码（MallRpcErrno）：1026 同步错、1027 不在时间窗、1028 次数不对、1029 商品不对、1030 钱不够。
"""
from datetime import datetime, timedelta, timezone

from ..core.clock import JST
from . import bag as B
from . import currency as CUR
from . import offline_reward as OR
from .bag import Rules
from .gacha_pools import QuestView
from .mail import bag_fits, full
from .role_instances import add_dupes, grant, slots_left
from . import training_event as TE
from . import trigger as TR

SUCCESS, SYNC_ERROR, ILLEGAL_PERIOD, ILLEGAL_TIMES, ILLEGAL_GOODS, CURRENCY_INSUFFICIENT, UNKNOWN = 1025, 1026, 1027, 1028, 1029, 1030, 65535
MONEY = 0
RESET_DAILY, RESET_WEEKLY = 100, 301
FIRST_CHARGE, FIRST_MAIL = "first_charge", 1005
SAVE_KEYS = ("mall_bought", "mall_start", FIRST_CHARGE)


class Refused(Exception):
    def __init__(self, errno):
        super().__init__(errno)
        self.errno = errno


class View(QuestView):
    """触发器条件用的玩家状态：任务（同扭蛋）加物品个数、货币、等级；别的条件抛 NotImplementedError（当不满足）。"""

    def __init__(self, s):
        super().__init__(s)
        self.s = s

    def item_count(self, iid, backpack=0):
        return B.count(self.s, iid)

    def currency(self, t):
        return CUR.get(self.s, t)

    def level(self, ltype):
        return (int(self.s.get("player_lv") or 1), 0) if ltype == 1 else None


def _stamp(text, tz):
    """yyyymmddhhmm（_time_zone 时区）→ 时间戳；空 = None。"""
    if not text:
        return None
    t = datetime.strptime(str(text), "%Y%m%d%H%M").replace(tzinfo=timezone(timedelta(hours=tz)))
    return t.timestamp()


def in_window(row, now):
    start, end = _stamp(row["_start_time"], row["_time_zone"]), _stamp(row["_end_time"], row["_time_zone"])
    return (start is None or now >= start) and (end is None or now <= end + 59)          # 结束时间写到分钟，那一分钟算在里面


def period(row, day):
    """限购次数的周期号：同一个号里累加，号变了从 0 算。"""
    kind = row["_reset_type"]
    if kind == RESET_DAILY:
        return day.toordinal()
    if kind == RESET_WEEKLY:
        return (day.toordinal() - 4) // 7                                              # 周四起算一周（0001-01-01 是周一）
    return 0


def bought(s, row, day):
    entry = (s.get("mall_bought") or {}).get(str(row["_id"]))
    return int(entry[1]) if entry and int(entry[0]) == period(row, day) else 0


def is_valid(design, s, row, now):
    if not in_window(row, now):
        return False
    source, _, week = str(row["_registration_id"]).rpartition(".")
    if source == "local.brawl" and int(week) != TE.brawl_week(TE.today(now)):
        return False
    tid = row["_trigger_id"]
    if not tid:
        return True
    try:
        return TR.check(design, tid, View(s))
    except NotImplementedError:
        return False


def valid_goods(design, s, now, day):
    """现在有效的商品 → 同步用的字典；顺便记下第一次出现的时间（s["mall_start"]）。"""
    out, start = {}, dict(s.get("mall_start") or {})
    for rid, row in sorted(design.table("mall").items()):
        if not is_valid(design, s, row, now):
            continue
        if row["_holding_time"]:
            start.setdefault(str(rid), int(now))
        out[str(rid)] = {"id": rid, "buy_times": bought(s, row, day), "handle_order": 0, "time_limit_starting_time": start[str(rid)] if row["_holding_time"] else 0}
    s["mall_start"] = start
    return {"goods_dic": out}


def _cost(row, times):
    """要付的 [(货币种类, 数量)]。现金（0）免费获得；其余都照扣，有偿 BC（2）由货币服务只花有偿部分。"""
    kind = row["_currency_type"]
    if kind == MONEY:
        return []
    return [(kind, row["_price"] * times)]


def charge_of(row):
    """BC 充值行（design/mall_charge.py 补的）：_registration_id 是 local.bc.<有偿本金>.<附送无偿>，返回 (本金, 附送)；别的行返回 None。"""
    parts = str(row["_registration_id"]).split(".")
    if row["_currency_type"] == MONEY and len(parts) == 4 and parts[:2] == ["local", "bc"] and parts[2].isdigit() and parts[3].isdigit():
        return int(parts[2]), int(parts[3])
    return None


def _record(s, row_id, row, times, day):
    book = dict(s.get("mall_bought") or {})
    book[str(row_id)] = [period(row, day), bought(s, row, day) + times]
    s["mall_bought"] = book


def first_charge(design, s, ts):
    """第一次充值的奖励邮件。返回寄了没有。"""
    m = design.row("mail", FIRST_MAIL)
    if s.get(FIRST_CHARGE) or not m or full(s):
        return False
    text = lambda i: (design.row("text_jp", i) or {}).get("_text") or ""
    s[FIRST_CHARGE] = int(ts)
    s.setdefault("mails", []).append({"uid": "first-charge", "format": 1, "read": False, "ts": int(ts), "sender": "運営チーム",
                                      "subject": text(m["_subject"]), "content": text(m["_content"]), "giftbox": m["_gift"]})
    return True


def buy(design, s, row_id, times, now, day, rewards):
    """买 row_id 的 times 份。返回 {"id", "changes", "updates", "roles", "gave_roles", "got"}（同邮件领取）；不行抛 Refused。"""
    row = design.row("mall", row_id)
    if row is None:
        raise Refused(ILLEGAL_GOODS)
    if not is_valid(design, s, row, now):
        raise Refused(ILLEGAL_PERIOD)
    limit = row["_times_limited"]
    if times < 1 or (limit and bought(s, row, day) + times > limit):
        raise Refused(ILLEGAL_TIMES)
    charge = charge_of(row)
    if charge:                                                                         # 充值：本金记有偿 BC，附送记无偿 BC，不扣任何东西
        before = CUR.get(s, CUR.BC)
        value, updates = CUR.charge(s, charge[0] * times, charge[1] * times)
        _record(s, row_id, row, times, day)
        return {"id": row_id, "changes": [], "updates": updates, "roles": [], "gave_roles": False, "mailed": first_charge(design, s, now),
                "got": {"currency": {CUR.BC: value - before}, "items": {}, "roles": {}}}                  # 到持有上限时实际入账的可能比标的少
    costs = _cost(row, times)
    if costs and not CUR.can_pay(s, costs):
        raise Refused(CURRENCY_INSUFFICIENT)
    if row_id == OR.GOODS:
        at = datetime.fromtimestamp(now, JST)
        today = OR.roll(design, s, at)
        if today["paid"]:
            raise Refused(ILLEGAL_TIMES)
        updates = CUR.spend(s, costs)[1]
        OR.unlock(today, at)
        _record(s, row_id, row, times, day)
        return {"id": row_id, "changes": [], "updates": updates, "roles": [], "gave_roles": False, "got": {"currency": {}, "items": {}, "roles": {}}}
    part = rewards.resolve(row["_goods_box"], force=1) if row["_goods_box"] else None
    got = {"currency": {}, "items": {}, "roles": {}}
    for kind in got:
        for k, v in ((part or {}).get(kind) or {}).items():
            got[kind][k] = v * times
    if not any(got.values()):
        raise Refused(ILLEGAL_GOODS)                                                  # 没有内容的商品不卖（不能扣了费什么都不给）
    if sum(got["roles"].values()) > slots_left(s):
        raise Refused(ILLEGAL_GOODS)
    equipped = B.equipped_slots(s.get("orbments"))
    if not bag_fits(design, s, got["items"], equipped):
        raise Refused(ILLEGAL_GOODS)
    rules, changes, updates, new, gave = Rules(design), [], [], [], False
    if costs:
        ok, spent = CUR.spend(s, costs)
        if not ok:
            raise Refused(CURRENCY_INSUFFICIENT)
        updates += spent
    for t, n in sorted(got["currency"].items()):
        updates += CUR.grant(s, t, n)[1]
    for iid, n in sorted(got["items"].items()):
        changes += B.grant(s, rules, iid, n, False, None, equipped)
    for rid, n in sorted(got["roles"].items()):
        if grant(s, rid) == "new":
            new.append(rid)
            n -= 1
        if n > 0:
            add_dupes(s, rid, n)
        gave = True
    _record(s, row_id, row, times, day)
    return {"id": row_id, "changes": changes, "updates": updates, "roles": new, "gave_roles": gave, "got": got}
