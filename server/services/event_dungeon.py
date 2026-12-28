"""活动副本的列表（6a）：哪些副本今天开着、列表 JSON 怎么拼。纯函数。

开没开（services/schedule.is_active("event_dungeon", id)）：
  - 原版排期表 cron 里按星期写了每日重置的（三种 みっしぃ(LE)の秘境 1003 – 1005、每天开的 101 ジオフロント-訓練場）照表轮换；
  - 其余的一次性活动（1001 執行者の栄光 等，表里写死的是 2019 – 2020 年）由管理页选，写 config/schedule.json 的 event_dungeon；
    默认一个都不开（手册 E.1：wiki 只列了训练场和三种秘境）。
  候选（candidates）= 副本号 1000 以上、名字不是占位文本、不按星期轮换的；1 – 3 是主线的ジオフロント，不在活动列表里。

列表 JSON（反汇编手游 PlayerEventDungeon.SetEventList）：{活动键: {...}}，活动键是副本号的字符串（EventDungeon 的构造按 "_" 切，
只有一段时整段就是 id，再按 id 取 event_dungeon 的行）。客户端只读这几个键：
  "1"  开始时间（long，列表按它从大到小排）       "2"  剩余秒数（选关面板的倒计时）
  "3"  解锁状态（long 列表；手游的界面不读，照旧实现给 −1 = 开着）
  "9"  各难度今天还能通关几次（int 列表，−1 不限；界面显示「剩余 / 表里的上限」）
  "10" 是否已过期（1 = 是）
手游没有用钥匙解锁难度这回事：解锁 21、买活动钥匙 41、开始 37 在手游客户端里没有调用者，选关面板按 dgn_section_info._ap_ticket 扣普通 AP。
通关次数的记账在 6e 做，这里先按表里的上限发。
依据见本地 docs/mobile/07-进度与实施手册.md 6a、A.19、F.1。
"""
import json
import os
from datetime import datetime, timedelta

from ..core.clock import DAY_START, JST, business_day
from . import schedule

PLACEHOLDER = ">////<"
LATE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "pc_event_dungeons.json")
# 副本（event_dungeon._instanceId）→ 难度（dgn_section_info 的行），表里没有这层对应（原来是服务器 GET_LIST 下发的）。
# 按 section 的名字对：執行者の栄光-ノーマル / ハード / ナイトメア 这样名字以副本名开头的归这个副本；两个「猟兵団《赤い星座》の逆襲」
# 副本（1012、1014）和两个同名 section（1020、1024）按编号顺序配（和 D4 楼层表 design/dungeon_floors.py 的 SECTIONS 同一个顺序）。
# 段数和 event_dungeon._passLimit 的个数一致（客户端按下标同时取两边）。名字是占位文本的副本没有配（不开放）。
SECTIONS = {2: [4, 5, 6], 3: [7], 4: [8], 101: [101],                                 # 2 – 4 是教学用的ジオフロント（中級 / 上級 / 究極、Ａ区画、訓練場）
            1001: [1001, 1002, 1003], 1002: [1004], 1003: [1005], 1004: [1006], 1005: [1007], 1006: [1008],
            1008: [1012], 1009: [1013], 1012: [1020], 1014: [1024],
            **{901 if i == 0 else 101 + i: [2022 + i, *range(2001 + i * 3, 2004 + i * 3)] for i in range(7)},   # PC 版移来的（design/pc_dungeon.py），装了才有：七种セピス探索地
            **{124 + i: [2050 + i, *range(2029 + i * 3, 2032 + i * 3)] for i in range(7)},                      # 同上，ドロップUP
            108: [3204, 3201, 3202, 3203], 109: [3604, 3601, 3602, 3603],                     # 同上：ミラの宝物庫、みっしぃ☆パラダイス（初級 / 中級 / 上級 / 究極）
            117: [3651, 3652, 3653], 118: [3701, 3702, 3703], 119: [3751, 3752, 3753]}        # 覚醒用 / 訓練用 / クラフト育成用：夢のみっしぃパラダイス
with open(LATE, encoding="utf-8") as _f:                                                               # 同上：后期活动，クオーツの宝物庫
    SECTIONS.update({e["instance"]: list(range(e["first"], e["first"] + e["tiers"])) for e in json.load(_f)["events"]})
SECTIONS[249] = list(range(3801, 3808))
TRAINING = 101                                                # 从这个副本号起是活动副本；2 – 4 是主线和教学用的
PORTED = range(102, 1000)                                     # PC 版移来的副本沿用 PC 的实例号（901 除外，手游的 101 是训练场）
FIRST_EVENT = 1000                                            # 1 – 3 是主线的ジオフロント，101 是训练场（cron 每天开）


def _text(design, text_id):
    for table in ("text_jp", "text"):
        row = design.row(table, text_id)
        if row and row["_text"] and not row["_text"].startswith("字符串编号错误"):
            return row["_text"]
    return None


def name_id(design, row):
    inst = design.row("dgn_instance_info", row["_instanceId"])
    return inst["_instNameId"] if inst else None


def name(design, row):
    text = _text(design, name_id(design, row))
    return None if not text or text.startswith(PLACEHOLDER) else text


def limits(row):
    return [int(x) for x in str(row["_passLimit"]).split(",") if x.strip()]


def remaining(row, counts):
    """各难度今天还能通关几次（-1 = 不限）。counts：今天各 section 通关几次 {section 字符串: 次数}。"""
    sections = SECTIONS.get(row["_instanceId"], [])
    return [cap if cap < 0 else max(0, cap - int(counts.get(str(sections[i]), 0) if i < len(sections) else 0))
            for i, cap in enumerate(limits(row))]


def candidates(design):
    """管理页里能选的一次性活动副本：[(行, 名字)]，按副本号排。"""
    weekly = schedule.weekly_dungeons(design)
    out = []
    for row in sorted(design.table("event_dungeon").values(), key=lambda r: r["_id"]):
        text = name(design, row)
        if row["_id"] > FIRST_EVENT and row["_id"] not in weekly and text:
            out.append((row, text))
    return out


def listed(design, day):
    """这个业务日列表里的副本行，按 _bannerSortOrder、副本号排。"""
    rows = [r for r in design.table("event_dungeon").values() if schedule.is_active(design, "event_dungeon", r["_id"], day)]
    return sorted(rows, key=lambda r: (r["_bannerSortOrder"], r["_id"]))


def list_json(design, now, counts=None):
    """公开列表应答的 JSON。now：带时区的现在；counts：今天各 section 通关几次（"9" 是各难度剩余次数）。"""
    day = business_day(now)
    day_end = datetime(day.year, day.month, day.day, tzinfo=JST) + DAY_START + timedelta(days=1)
    rest = int((day_end - now).total_seconds())
    stamp = int(now.timestamp())
    out = {}
    for n, row in enumerate(listed(design, day)):
        caps = limits(row)
        out[str(row["_id"])] = {"1": stamp - n, "2": rest, "3": [-1] * len(caps), "9": remaining(row, counts or {}), "10": 0}
    return json.dumps(out, separators=(",", ":"))


def instance_list_json(instance, cleared, ranks=None):
    """地城 GET_LIST 应答的 JSON：这个副本各难度的 InstanceListData（键和 PC 版同名类的 JsonProperty 一致，反汇编手游同名类字段相同）：
    "1" section、"8" 显示（false 客户端直接隐藏）、"9" 通关过、"10" 新（显示 New）、"11" 最好评价、"42" 开放时刻。
    cleared：通关过的 section（存档键 dgn_cleared）；ranks：{section: 最好评价}（dgn_ranks）。没有配的副本回空列表。"""
    from . import dungeon_result as DR
    done = {int(x) for x in cleared or ()}
    return json.dumps([{"1": sec, "8": True, "9": sec in done, "10": sec not in done, "11": DR.best_rank(cleared, ranks, sec), "42": 0}
                       for sec in SECTIONS.get(int(instance), [])], separators=(",", ":"))


def original_dates(design):
    """{副本号: (开始日, 结束日)}：cron 里这个副本最早、最晚的按日期写的行（一次性活动的原版档期，管理页按它筛选）。"""
    found = {}
    for r in design.table("cron").values():
        if r["_action"] == schedule.ACT_DUNGEON and r["_year"] and not r["_wday"]:
            day = "%04d-%02d-%02d" % (int(r["_year"]), int(r["_month"]), int(r["_day"]))
            lo, hi = found.get(r["_intargs"][0], (day, day))
            found[r["_intargs"][0]] = (min(lo, day), max(hi, day))
    return found
