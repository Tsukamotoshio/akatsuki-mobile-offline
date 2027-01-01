"""排期：某天开哪座塔、哪个秘境，限时内容开没开。判断"开没开"只有这一个入口，各模块不各写各的。

三个来源：
  1. 原版排期表 cron（设计包里带的、原来服务器用的表，塔的列表面板客户端也读）。按星期轮换的内容照它走：
       _action 4 / 5  开 / 关一座塔，_intargs[0] 是塔的序号（0 無限の塔、1 活动塔、2 烈巌、3 狂嵐、4 幻朧）；
       _action 3      活动副本，_intargs = [event_dungeon 的 id, 操作码]，操作码 24 = 每日重置（开着的日子才有）；
       _action 1      每周重置（周四）。
     _wday 是逗号分隔的星期，1 = 周日 … 7 = 周六（客户端 CheckTowerOpen 用 DayOfWeek + 1）；空 = 按年月日的一次性行。
     开放都在 06:00、关闭在第二天 05:59，正好是一个业务日，所以这里只按业务日（core/clock.business_day）判断。
  2. 配置 config/schedule.json：表里写死了过去日期的一次性内容（限定卡池、活动副本、限时训练关）和每周活动加成，
     原版靠运营排期，这里由玩家选（管理界面的下拉菜单写这个文件；没有文件就用 DEFAULTS）。
     每次用到时按文件修改时间重读，改了不用重启服务器（客户端要重登才会重新拉列表）。
     「固定今天是哪天」以后也放这个文件（做管理界面时加，时钟那边已有 FixedClock）。
  3. 每年按日历重复的限时登录奖励 rules/login_campaigns.json，和收奖励里的券的卡池。
依据见本地 docs/mobile/07-进度与实施手册.md 附录 B.9、B.13、F.1、F.3。
"""
import functools
import json
import logging
import os
from datetime import date, timedelta

log = logging.getLogger(__name__)
CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                           "config", "schedule.json")
CAMPAIGNS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "login_campaigns.json")
DEFAULTS = {
    "gacha_limited": [30471],     # 激活的限定卡池（gacha_box 的 id）；默认是停服前最后一期
    "event_dungeon": [],          # 开着的一次性活动副本（event_dungeon 的 id）：默认不开（手册 E.1：wiki 只列了训练场和三种秘境，其余等用户在管理页开）；按星期轮换的不用选
    "training_event": {},          # 开放的历史活动关卡 {"书-章[#第几次]": "开放日 YYYY-MM-DD"}（services/training_event.catalog 的键）
    "period": "",                 # 管理页普通设置选的是原版哪一期（开始日；空 = 自己选的）：只给管理页显示，开什么看上面三项
    "campaign": [],               # 生效的每周活动加成（名字由用到它的模块定，见手册 F.3）
}
MOVED = {30464: 30964}         # 旧号: 新号。30464 现在按日历自己开，以前选它的配置要的是同一组收 BC 的那个（design/gacha_history.BC_BOX）
ACT_WEEKLY, ACT_DUNGEON, ACT_TOWER_OPEN, ACT_TOWER_CLOSE = 1, 3, 4, 5
OP_DAILY_RESET = 24
_cache = {"path": None, "mtime": None, "data": DEFAULTS}


def config():
    """当前配置（只读，别改返回的列表）。文件没有就是默认值；文件坏了记日志、沿用上一次读到的。"""
    try:
        st = os.stat(CONFIG_PATH)
        mtime = (st.st_mtime_ns, st.st_size)                   # 修改时间精度粗的文件系统上，同一刻内改两次只看时间会读到旧的：再加上大小
    except OSError:
        return DEFAULTS
    if (_cache["path"], _cache["mtime"]) != (CONFIG_PATH, mtime):
        _cache.update(path=CONFIG_PATH, mtime=mtime)
        try:
            with open(CONFIG_PATH, encoding="utf-8-sig") as f:
                data = json.load(f)
            if not isinstance(data, dict) or set(data) - set(DEFAULTS):
                raise ValueError("顶层要是对象，可用的项：%s" % "、".join(DEFAULTS))
            for k, v in data.items():
                if k == "training_event":
                    if v == []:                                   # 旧格式的空列表（改成字典之前的默认值）
                        data[k] = v = {}
                    if not isinstance(v, dict) or any(not isinstance(a, str) or not isinstance(b, str) or not _iso(b) for a, b in v.items()):
                        raise ValueError("training_event 要是 {活动键: 开放日 YYYY-MM-DD}")
                    continue
                if k == "period":
                    if not isinstance(v, str):
                        raise ValueError("period 要是开始日的文本")
                    continue
                if not isinstance(v, list) or any(isinstance(x, bool) or not isinstance(x, (str if k == "campaign" else int)) for x in v):
                    raise ValueError("%s 要是%s的列表" % (k, "名字" if k == "campaign" else "整数 id"))
            if "gacha_limited" in data:
                data["gacha_limited"] = list(dict.fromkeys(MOVED.get(i, i) for i in data["gacha_limited"]))
            _cache["data"] = {**DEFAULTS, **data}
        except (OSError, ValueError) as e:
            log.error("排期配置 %s 读不了（%s），沿用之前的", CONFIG_PATH, e)
    return _cache["data"]


def _iso(text):
    try:
        date.fromisoformat(text)
        return True
    except ValueError:
        return False


def weekday(day: date) -> int:
    """cron 表的星期：1 = 周日 … 7 = 周六。"""
    return (day.weekday() + 1) % 7 + 1


def _wdays(row):
    return {int(x) for x in row["_wday"].split(",") if x.strip()}


def _date(row):
    return date(int(row["_year"]), int(row["_month"]), int(row["_day"]))


def open_towers(design, day: date):
    """这个业务日开着的塔的序号（排好序）。按星期的塔看开放行的星期；按日期的看 开放日 ≤ 今天 < 关闭日。
    假定每座按日期的塔只有一对开 / 关行（原表如此）。"""
    rows = design.table("cron").values()
    closes = {r["_intargs"][0]: r for r in rows if r["_action"] == ACT_TOWER_CLOSE and not r["_wday"]}
    out = set()
    for r in rows:
        if r["_action"] != ACT_TOWER_OPEN:
            continue
        no = r["_intargs"][0]
        if r["_wday"]:
            if weekday(day) in _wdays(r):
                out.add(no)
        elif _date(r) <= day and (no not in closes or day < _date(closes[no])):
            out.add(no)
    return sorted(out)


def weekly_dungeons(design):
    """{活动副本 id: 开放的星期集合}：cron 里按星期写了每日重置的那几个（三种秘境、每天开的训练场）。"""
    return {r["_intargs"][0]: _wdays(r) for r in design.table("cron").values()
            if r["_action"] == ACT_DUNGEON and r["_intargs"][1] == OP_DAILY_RESET and r["_wday"]}


@functools.cache
def _campaigns():
    with open(CAMPAIGNS, encoding="utf-8") as f:
        return json.load(f)


def by_calendar(box_id):
    """收登录奖励的券、按日历自己开关的卡池。"""
    return str(box_id) in _campaigns()["gacha"]


def gacha_season(box_id, day: date):
    """收登录奖励的券的卡池这个月开着时是哪一期（"2027-01"），不开是 None。换一期就是新的一箱。"""
    return day.strftime("%Y-%m") if day.month in _campaigns()["gacha"].get(str(box_id), ()) else None


def login_campaigns(day: date):
    """这个业务日开着的限时登录奖励：{组: (第一天, 结束后的第一天)}。"""
    out = {}
    for group, rule in _campaigns().items():
        if not group.isdigit():
            continue
        for year in (day.year, day.year - 1):                         # 跨年的活动在 1 月里看是去年开始的
            if "month" in rule:
                start, end = date(year, rule["month"], 1), date(year + rule["month"] // 12, rule["month"] % 12 + 1, 1)
            else:
                start = date.fromisoformat("%d-%s" % (year, rule["start"]))
                end = start + timedelta(rule["days"])
            if start <= day < end:
                out[int(group)] = (start, end)
    return out


def is_active(design, kind, rid, day: date) -> bool:
    """限时内容开没开。kind：gacha_limited / event_dungeon / training_event。
    活动副本里按星期轮换的照 cron 表，其余都看配置里选没选；收登录奖励的券的卡池另外按月开。"""
    if kind == "event_dungeon":
        weekly = weekly_dungeons(design)
        if rid in weekly:
            return weekday(day) in weekly[rid]
    if kind == "gacha_limited" and gacha_season(rid, day):
        return True
    return rid in config()[kind]


def campaign(name) -> bool:
    """某个每周活动加成现在生不生效。"""
    return name in config()["campaign"]


def crossed_weekly_reset(design, previous, day: date) -> bool:
    """从 previous（ISO 日期串或 date，None = 第一次登录）到 day 之间有没有经过每周重置日（cron 的 action 1，周四）。
    new_day 的订阅者用它决定要不要做每周重置；隔了一周以上没上线也算经过。"""
    if previous is None:
        return False
    if isinstance(previous, str):
        previous = date.fromisoformat(previous)
    resets = set()
    for r in design.table("cron").values():
        if r["_action"] == ACT_WEEKLY:
            resets |= _wdays(r)
    days = (day - previous).days
    return days >= 7 or any(weekday(previous + timedelta(n)) in resets for n in range(1, days + 1))
