"""训练活动（主线 / 素材探索地、活动关卡、大乱闘、战斗训练，表 training_event）的同步内容。纯函数。

同步（Sync 1 → 17）的 JSON 是客户端 TrainingEventSyncData 的五个字典，键是关卡号、值是整数（JSON 名 hidden / reward / reset / entrance / purchase）：
  reward    已通关的关卡。客户端 IsStageCleared（反汇编）：关卡有任务（_quest）→ 看任务是不是已完成；没有任务 → 看 reward 里有没有这个关卡号，
            只判有没有这个键，值不读（这里写 1）。下一关的前置（_cStage）、「已通关」标记都靠它。
  entrance  今天已经进过几次（每天 JST 06:00 清零，旧实现 qb_entrance；客户端用 _dailyTimes 减它算剩余次数）。
  purchase  BC 买次数的购买记录 {购买组: 次数}（旧实现 qb_purchase，购买还没做，一直是空的）。
  hidden    被「激活」的关卡 {关卡号: 一个时刻（UTC 秒）}。_closeType 为 1 的关卡要它里面有这一关、并且 设备的现在 > 值 + _closeParam × 60 才显示（反汇编 IsStageBrowsable，
            现在 ≤ 这个时刻就不显示）；reset 同理看 _extraResetType（全表为 0，空）。
            客户端的 _closeType 现有表里全是 0，设计包补丁（design/training_event_open.py）把日期窗已过的历史关卡（historic）改成 1、_closeParam 0，值给 HIDDEN_AT（一个早已过去的时刻），
            开不开由排期定：大乱闘当周、管理页选中的活动（见 open_rows）。Sync 发全量，换日时推 Activate 22 / Inactivate 23（modules/training_event.new_day）。
存档键 training_cleared：{关卡号字符串: 1}，战斗关打赢时记，宝箱关和没有任务的剧情关由 open_chest 记。
entrance（qb_entrance）、purchase（qb_purchase）沿用旧实现的键，Execute 由这里记账，换日时复位（new_day）。

客户端的「现在」（反汇编 PlayerTrainingEvent）：Sync 应答的第二个整数是服务器时间（秒），客户端用 1970-01-01 加它再加上本机经过的时间；
判断关卡开放时：星期 = (现在 − 6 小时) 的星期几（日曜 = 1 … 土曜 = 7，_weekday 列写的就是这个编号，空串 = 每天）、日期窗 = 开始 ≤ 现在 < 结束。
表里的日期窗和 6 点换日都是日本时间，所以客户端这套算术只在服务器发的是「日本时间的墙上时间」（UTC + 9 小时）时才对得上，这里按这个发（推断，依据是上面的算术和
表里 _dateTimeZone 是 9、日期窗写成 06:00–05:59）。以前一直发 0，客户端当现在是 1970 年，有日期窗的关卡永远显示没开放。
Execute 的校验照客户端 IsStageStartable / IsStageBrowsable：关卡有任务时任务状态要不是不可接、任务的浏览条件满足；前置关卡（_cStage）通关；_cTrigger 的条件满足；
开放星期和日期窗（历史关卡不看日期窗，看 open_rows）；每日次数（_dailyTimes，−1 不限）没用完。
"""
from datetime import date, datetime, timedelta, timezone

from ..core.clock import business_day
from . import bag as B
from . import currency as CUR
from . import dungeon as DG
from . import dungeon_battle as DB
from . import energy as EN
from . import trigger as TR
from . import schedule
from .mail import bag_fits
from .gacha_pools import QuestView

PENDING = "qb_pending"                                                    # 打赢了、任务还没完成的一关 {"quest": 任务}：面板重开时才完成，报酬的弹窗要在街区里弹（旧存档里带 "te"，礼盒也还没发）
COMEBACK, COMEBACK_EVENT = "comeback", "3-10009#2"                         # 存档键：回归的账号 {"since": 哪天回来的, …}（services/comeback）；回归期间开放的那一期
SAVE_KEYS = ("training_cleared", "qb_entrance", "qb_purchase", PENDING)
KEYS = (*SAVE_KEYS, *EN.KEYS, *B.STORE, "currencies")
READ = (COMEBACK, "quests", "player_lv", "orbments", "backpack_buys", "ship_bonus", "achievements")             # backpack_buys：背包变化推送里算容量要读；achievements：扫荡要看评价星达成了没有
RUSH_ITEM, RUSH_MAX = 98, 10                                              # TrainingEventRushDefine：自動訓練チケット（物品 98）每回 1 张，一次 1 – 10 回
JST_HOURS, RESET_HOURS = 9, 6
HISTORIC_BEFORE = "203001010000"                                           # 日期窗在这之前结束的关卡是「历史关卡」：设计包里改成靠 hidden 开关（design/training_event_open.py），由排期决定开不开
BRAWL_START, BRAWL_WEEKS = date(2023, 6, 1), 5                             # 大乱闘表里只有 2023-06-01（周四）起 5 周的内容，每周四换，5 周一循环
HIDDEN_AT = 1                                                             # hidden 的值：早已过去的时刻（_closeParam 0，客户端要 现在 > 值 才显示）
CLEARED = "training_cleared"                                              # 存档键：通关过哪些关 {关: 1}
RUN_GAP_DAYS = 30                                                         # 同一章里相隔超过这么多天的两批关卡算两次活动


class Refused(Exception):
    pass


def mark_cleared(s, stage):
    s[CLEARED] = {**(s.get(CLEARED) or {}), str(int(stage)): 1}


def new_day(design, s):
    """每天的进入次数复位；不限次数的关一直累加。"""
    rows = {te: stage(design, te) for te in s.get("qb_entrance") or {}}
    s["qb_entrance"] = {te: n for te, n in (s.get("qb_entrance") or {}).items() if not rows[te] or rows[te]["_dailyTimes"] <= 0}


def battle_spec(design, row):
    """战斗关的敌人编成。敌人组：有触发器取触发器的开战动作，没有触发器（4273 关里 3021 个战斗关）取关卡行的 _action；编成在 rules/stage_battles.json。
    背景取触发器的，没有就用默认的；关卡说明里写的规则见 dungeon_battle.stage_rules。"""
    action = design.row("trigger", row["_trigger"]) or {}
    group = action.get("_aBattleMobGroup") or 0 if row["_trigger"] else int(row["_action"])
    first, *later = DB.waves(design, group, "stage-%d" % row["_id"], DB.rules(DB.STAGES), {}, action.get("_aBattleScene") or DG.BATTLE_SCENE)
    said = (design.row("text_jp", row["_newDesc"]) or {}).get("_text") or ""
    return {**first, "next": later, "te": row["_id"], "trigger_id": row["_trigger"], "source": "training", **DB.stage_rules(said)}


def lesson(design, quest, done):
    """教学关（_type 0）放教学剧情的触发器：没做完的找带剧情、能完成任务的那个，重看的找条件是任务已完成的那个；没有给 0。"""
    for tid, t in design.table("trigger").items():
        if t["_aAvgEnabled"] and quest in (t["_aQuestId"], t["_cQuestId"]):
            if (t["_cQuestEnabled"] and t["_cQuestStatus"] == TR.COMPLETED) if done else (t["_aQuestEnabled"] and t["_aQuestAtype"] == 1):
                return tid
    return 0


def panel_seconds(now_ts):
    """Sync 应答里给客户端的「服务器时间」：日本时间的墙上时间（见开头）。"""
    return int(now_ts) + JST_HOURS * 3600


def stage(design, te):
    return design.row("training_event", int(te))


def _stamp(text, tz):
    return datetime.strptime(str(text), "%Y%m%d%H%M").replace(tzinfo=timezone(timedelta(hours=tz))).timestamp()


def historic(row):
    return bool(row["_dateEnd"]) and row["_dateEnd"] < HISTORIC_BEFORE


def _day(text):
    return date(int(text[:4]), int(text[4:6]), int(text[6:8]))


class Catalog:
    """历史关卡（historic）的分组，每份设计表算一次。
    brawl：{第几周: [关卡号]}，大乱闘（书 2）里开始日落在 BRAWL_START 起 5 周内的关；
    activities：{键: {"book", "chapter", "run", "name": 章名的文本号, "start" / "end": 原来的开始 / 结束日, "rows": {关卡号: 比首关晚几天开}}}，其余的历史关按「书-章」分，同一章里隔了 RUN_GAP_DAYS 天以上的算另一次，
    键是「书-章」，第二次起是「书-章#次」。一次活动里各关的 _dateStart 不同时（逐日放关），开放日 + 这个天数差就是这关的开放日。"""

    def __init__(self, design):
        self.brawl = {w: [] for w in range(BRAWL_WEEKS)}
        self.activities = {}
        chapters = {}
        for row in design.table("training_event").values():
            if not historic(row):
                continue
            start = _day(row["_dateStart"])
            week = (start - BRAWL_START).days // 7
            if row["_book"] == 2 and 0 <= week < BRAWL_WEEKS:
                self.brawl[week].append(row["_id"])
            else:
                chapters.setdefault((row["_book"], row["_chapter"]), []).append((start, row["_id"], row))
        for (book, chapter), found in sorted(chapters.items()):
            found.sort()
            runs, last = [], None
            for start, rid, row in found:
                if last is None or (start - last).days > RUN_GAP_DAYS:
                    runs.append([])
                runs[-1].append((start, rid, row))
                last = start
            for n, run in enumerate(runs, 1):
                key = "%d-%d" % (book, chapter) + ("#%d" % n if n > 1 else "")
                self.activities[key] = {"book": book, "chapter": chapter, "run": n, "name": run[0][2]["_chapterStr"],
                                        "start": run[0][0].isoformat(), "end": _day(max(r["_dateEnd"] for _, _, r in run)).isoformat(),
                                        "rows": {rid: (start - run[0][0]).days for start, rid, _ in run}}


def catalog(design):
    cat = getattr(design, "_te_catalog", None)
    if cat is None:
        cat = Catalog(design)
        design._te_catalog = cat
    return cat


def brawl_week(day):
    return ((day - BRAWL_START).days // 7) % BRAWL_WEEKS


def open_rows(design, day, config=None, back=None):
    """这个业务日开着的历史关卡（关卡号集合）：大乱闘当周的所有章，加上配置里选中的活动里已经到开放日的关；back：这个账号哪天回归的，回归活动照原来的天数开。"""
    cat = catalog(design)
    out = set(cat.brawl[brawl_week(day)])
    chosen = list((schedule.config()["training_event"] if config is None else config).items())
    if back and (act := cat.activities.get(COMEBACK_EVENT)) and day <= date.fromisoformat(back) + (date.fromisoformat(act["end"]) - date.fromisoformat(act["start"])):
        chosen.append((COMEBACK_EVENT, back))
    for key, since in chosen:
        act = cat.activities.get(key)
        if act:
            start = date.fromisoformat(since)
            out |= {rid for rid, off in act["rows"].items() if start + timedelta(off) <= day}
    return out


def today(now_ts):
    return business_day(datetime.fromtimestamp(now_ts, timezone.utc))


def back_since(s):
    return (s.get(COMEBACK) or {}).get("since")


def hidden_data(design, now_ts, back=None):
    """Sync 的 hidden / Activate 的值：{关卡号: HIDDEN_AT}。"""
    return {rid: HIDDEN_AT for rid in open_rows(design, today(now_ts), back=back)}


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
    if row is None or not weekday_open(row, now_ts):
        raise Refused("不在开放时间")
    if historic(row):
        if te not in open_rows(design, today(now_ts), back=back_since(s)):
            raise Refused("这一期活动没开放")
    elif not in_window(row, now_ts):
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
    奖励编辑器是原作者的功能，不搬。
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
    """宝箱关（_type 2）和剧情关（_type 0）里没有任务的：不战斗，Execute 就算通关。每次给 _rushGift，第一次再给 _clearGift（和战斗关一样：_rushGift 是每次通关的奖励，_clearGift 是第一次通关的奖励）；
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


def sync_data(s, hidden=None):
    return {"hidden": _ints(hidden), "reward": _ints(s.get("training_cleared")), "reset": {},
            "entrance": _ints(s.get("qb_entrance")), "purchase": _ints(s.get("qb_purchase"))}
