"""训练活动（主线 / 素材探索地、活动关卡、大乱闘、战斗训练，表 training_event）的同步内容。纯函数。

同步（Sync 1 → 17）的 JSON 是客户端 TrainingEventSyncData 的五个字典，键是关卡号、值是整数（JSON 名 hidden / reward / reset / entrance / purchase）：
  reward    已通关的关卡。客户端 IsStageCleared（反汇编）：关卡有任务（_quest）→ 看任务是不是已完成；没有任务 → 看 reward 里有没有这个关卡号，
            只判有没有这个键，值不读（这里写 1）。下一关的前置（_cStage）、「已通关」标记都靠它。
  entrance  今天已经进过几次（每天 JST 06:00 清零，旧实现 qb_entrance；客户端用 _dailyTimes 减它算剩余次数）。
  purchase  BC 买次数的购买记录 {购买组: 次数}（旧实现 qb_purchase，购买还没做，一直是空的）。
  hidden    被「激活」的关卡。只有 _closeType 不为 0 的关卡才看它，reset 同理看 _extraResetType；现有数据 4273 关这两列全是 0，
            所以这两个字典永远是空的；Activate 22 / Inactivate 23 推送是改 hidden 用的，也不会发。
存档键 training_cleared：{关卡号字符串: 1}，战斗训练胜利时由桥记下（旧实现 training.after_battle 是胜利的收尾钩子），宝箱关开箱时由 open_chest 记。
entrance（qb_entrance）、purchase（qb_purchase）沿用旧实现的键，Execute 由这里记账，每天复位还在旧代码（training._rollover_daily）。

客户端的「现在」（反汇编 PlayerTrainingEvent）：Sync 应答的第二个整数是服务器时间（秒），客户端用 1970-01-01 加它再加上本机经过的时间；
判断关卡开放时：星期 = (现在 − 6 小时) 的星期几（日曜 = 1 … 土曜 = 7，_weekday 列写的就是这个编号，空串 = 每天）、日期窗 = 开始 ≤ 现在 < 结束。
表里的日期窗和 6 点换日都是日本时间，所以客户端这套算术只在服务器发的是「日本时间的墙上时间」（UTC + 9 小时）时才对得上，这里按这个发（推断，依据是上面的算术和
表里 _dateTimeZone 是 9、日期窗写成 06:00–05:59）。以前一直发 0，客户端当现在是 1970 年，有日期窗的关卡永远显示没开放。
Execute 的校验照客户端 IsStageStartable / IsStageBrowsable：关卡有任务时任务状态要不是不可接、任务的浏览条件满足；前置关卡（_cStage）通关；_cTrigger 的条件满足；
开放星期和日期窗；每日次数（_dailyTimes，−1 不限）没用完。_closeType 不为 0 的关卡现有数据里没有，不处理。
"""
from datetime import datetime, timedelta, timezone

from . import bag as B
from . import currency as CUR
from . import energy as EN
from . import trigger as TR
from .mail import bag_fits
from .gacha_pools import QuestView

SAVE_KEYS = ("training_cleared", "qb_entrance", "qb_purchase")
KEYS = (*SAVE_KEYS, *EN.KEYS, "items", "item_slot_next", "currencies")
READ = ("quests", "player_lv", "orbments", "backpack_buys", "achievements")             # backpack_buys：背包变化推送里算容量要读；achievements：扫荡要看评价星达成了没有
RUSH_ITEM, RUSH_MAX = 98, 10                                              # TrainingEventRushDefine：自動訓練チケット（物品 98）每回 1 张，一次 1 – 10 回
JST_HOURS, RESET_HOURS = 9, 6


class Refused(Exception):
    pass


def mark_cleared(s, stage):
    book = dict(s.get("training_cleared") or {})
    book[str(int(stage))] = 1
    s["training_cleared"] = book


def panel_seconds(now_ts):
    """Sync 应答里给客户端的「服务器时间」：日本时间的墙上时间（见开头）。"""
    return int(now_ts) + JST_HOURS * 3600


def stage(design, te):
    return design.row("training_event", int(te))


def _stamp(text, tz):
    return datetime.strptime(str(text), "%Y%m%d%H%M").replace(tzinfo=timezone(timedelta(hours=tz))).timestamp()


def weekday_open(row, now_ts):
    days = [int(x) for x in str(row["_weekday"]).split(",") if x.strip()]
    if not days:
        return True
    wall = datetime.fromtimestamp(panel_seconds(now_ts) - RESET_HOURS * 3600, timezone.utc)
    return (wall.weekday() + 1) % 7 + 1 in days                        # Python 周一 = 0；日曜 = 1


def in_window(row, now_ts):
    tz = row["_dateTimeZone"]
    start = _stamp(row["_dateStart"], tz) if row["_dateStart"] else None
    end = _stamp(row["_dateEnd"], tz) if row["_dateEnd"] else None
    return (start is None or start <= now_ts) and (end is None or now_ts < end)


class View(QuestView):
    """触发器条件用的玩家状态：任务、物品个数、货币、玩家等级、平台（0 = 不限）；别的条件抛 NotImplementedError（当不满足）。"""
    platform = 0

    def __init__(self, s):
        super().__init__(s)
        self.s = s

    def item_count(self, iid, backpack=0):
        return B.count(self.s, iid)

    def currency(self, t):
        return CUR.get(self.s, t)

    def level(self, ltype):
        return (int(self.s.get("player_lv") or 1), 0) if ltype == 1 else None


def _holds(design, tid, view):
    try:
        return not tid or TR.check(design, tid, view)
    except NotImplementedError:
        return False


def cleared(design, s, te):
    """客户端 IsStageCleared：有任务看任务是不是已完成，没有看 training_cleared。"""
    row = stage(design, te)
    if row is None:
        return False
    if row["_quest"]:
        return TR.quest_status(design, View(s), row["_quest"]) == TR.COMPLETED
    return str(int(te)) in (s.get("training_cleared") or {})


def startable(design, s, te, now_ts):
    """这一关现在能不能进（客户端 IsStageStartable + IsStageBrowsable 里和服务器有关的部分）；不行抛 Refused。"""
    row = stage(design, te)
    view = View(s)
    if row is None or not weekday_open(row, now_ts) or not in_window(row, now_ts):
        raise Refused("不在开放时间")
    if row["_quest"]:
        qrow = design.row("quest", row["_quest"])
        if qrow is None or TR.quest_status(design, view, row["_quest"]) <= TR.UNSTARTABLE or not _holds(design, qrow["_triggerOnBrowse"], view):
            raise Refused("任务还不能接")
    if row["_cStage"] and not cleared(design, s, row["_cStage"]):
        raise Refused("前置关卡没通关")
    if not _holds(design, row["_cTrigger"], view):
        raise Refused("前置条件不满足")
    if row["_dailyTimes"] > 0 and int((s.get("qb_entrance") or {}).get(str(int(te))) or 0) >= row["_dailyTimes"]:
        raise Refused("今天的次数用完了")
    return row


def enter(design, s, rules, row, te, now_ts, times=1):
    """进关的花费和记账：AP（_ap）、入场道具（_consumItem：客户端挑战按钮要持有数不为 0 才放行，扣几个读不出来，这里每回扣 1 个，头目波可能是 2 个，没核实）、今天的进入次数加一次
    （扫荡一次进 times 回，都乘 times）。不行抛 Refused，s 可能改了一半，调用方丢弃整份工作副本。
    返回 {"ap_updates": [AP 更新 JSON], "changes": [背包变化]}。"""
    ap_updates, changes = [], []
    if row["_ap"] > 0:
        if EN.get(s, rules, EN.ACTION, now_ts) < row["_ap"] * times:
            raise Refused("AP 不够")
        ap_updates = EN.spend(s, rules, EN.ACTION, row["_ap"] * times, now_ts)[1]
    if row["_consumItem"]:
        ok, changes = B.take(s, row["_consumItem"], times, B.equipped_slots(s.get("orbments")))
        if not ok:
            raise Refused("缺少入场道具")
    entrance = dict(s.get("qb_entrance") or {})
    entrance[str(int(te))] = int(entrance.get(str(int(te))) or 0) + times
    s["qb_entrance"] = entrance
    return {"ap_updates": ap_updates, "changes": changes}


def rush(design, s, rules, rewards, te, times, now_ts):
    """扫荡（自動訓練）：战斗关通关、评价星全部达成之后，不开战，一次 times 回（1 – 10）直接拿奖励。
    客户端的按钮只在表里有评价星（_stageAchv）、有 _rushGift、_closeRush 不为真时出现，扣的东西也由它先检查：AP 和入场道具各乘回数，自動訓練チケット 每回 1 张。
    服务器再核一遍：能进（startable）、今天剩的次数够 times 回、通关过且评价星都拿到（星是旧实现的判法，客户端有没有这条没核对）。
    每回 _rushGift 抽一次（池子是随机的），分队经验 _rewardExp 每回一份；放不下就拒绝（抛 Refused，s 可能改了一半，调用方丢弃整份工作副本）。
    旧实现的扫荡还会发奖励编辑器的追加奖励、说明文食材、礼盒缺失时退回 _rewardType，这里都不做：表里可扫荡的 2121 关礼盒都在、都有内容、没有食材关；
    奖励编辑器是原作者的功能，战斗通关走旧代码还发，扫荡不发（要接的话在桥的 training_rushed 里补）。
    返回 {"ap_updates", "changes", "updates": 货币更新, "got": 得到的东西, "exp": 总分队经验, "entrance": 现在的进入次数}。"""
    row = startable(design, s, te, now_ts)
    if not 1 <= times <= RUSH_MAX:
        raise Refused("回数不对")
    if row["_type"] != 1 or row["_closeRush"] or not row["_rushGift"]:
        raise Refused("这关不能扫荡")
    if row["_dailyTimes"] > 0 and int((s.get("qb_entrance") or {}).get(str(int(te))) or 0) + times > row["_dailyTimes"]:
        raise Refused("今天的次数不够")
    stars = [a for a in row["_stageAchv"] if a]
    if not cleared(design, s, te) or not all(str(a) in (s.get("achievements") or {}) for a in stars):
        raise Refused("评价星还没拿齐")
    spent = enter(design, s, rules, row, te, now_ts, times)
    equipped = B.equipped_slots(s.get("orbments"))
    ok, changes = B.take(s, RUSH_ITEM, times, equipped)
    if not ok:
        raise Refused("自動訓練チケット不够")
    got = {"currency": {}, "items": {}}
    for _ in range(times):
        part = rewards.resolve(row["_rushGift"], force=1) or {}
        for kind in got:
            for k, v in (part.get(kind) or {}).items():
                got[kind][k] = got[kind].get(k, 0) + v
    if not bag_fits(design, s, got["items"], equipped):
        raise Refused("背包放不下")
    updates = []
    for t, n in sorted(got["currency"].items()):
        updates += CUR.grant(s, t, n)[1]
    bag = B.Rules(design)
    for iid, n in sorted(got["items"].items()):
        changes += B.grant(s, bag, iid, n, False, None, equipped)
    return {"ap_updates": spent["ap_updates"], "changes": spent["changes"] + changes, "updates": updates, "got": got,
            "exp": row["_rewardExp"] * times, "entrance": int(s["qb_entrance"][str(int(te))])}


def open_chest(design, s, te, rewards):
    """宝箱关（_type 2）：不战斗，Execute 就开。每次给 _rushGift，第一次再给 _clearGift（和战斗关一样：_rushGift 是每次通关的奖励，_clearGift 是第一次通关的奖励）；
    放不下就不开（抛 Refused，s 没动）。开了就记通关。返回 {"changes": 背包变化, "updates": 货币更新, "got": 得到的东西}。
    宝箱的礼盒里只有货币和物品（全表核对过：没有角色）。"""
    row = stage(design, te)
    first = str(int(te)) not in (s.get("training_cleared") or {})
    got = {"currency": {}, "items": {}}
    for gid in (row["_rushGift"], row["_clearGift"] if first else 0):
        part = (rewards.resolve(gid, force=1) or {}) if gid else {}
        for kind in got:
            for k, v in (part.get(kind) or {}).items():
                got[kind][k] = got[kind].get(k, 0) + v
    equipped = B.equipped_slots(s.get("orbments"))
    if not bag_fits(design, s, got["items"], equipped):
        raise Refused("背包放不下")
    rules, changes, updates = B.Rules(design), [], []
    for t, n in sorted(got["currency"].items()):
        updates += CUR.grant(s, t, n)[1]
    for iid, n in sorted(got["items"].items()):
        changes += B.grant(s, rules, iid, n, False, None, equipped)
    mark_cleared(s, te)
    return {"changes": changes, "updates": updates, "got": got}


def _ints(table):
    return {str(int(k)): int(v) for k, v in (table or {}).items()}


def sync_data(s):
    return {"hidden": {}, "reward": _ints(s.get("training_cleared")), "reset": {},
            "entrance": _ints(s.get("qb_entrance")), "purchase": _ints(s.get("qb_purchase"))}
