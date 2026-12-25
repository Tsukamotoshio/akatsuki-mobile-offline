"""フェスティバル（PlayerBeginnerCarnival）：7 个阶段，每阶段 4 类各 3 个任务，全部完成再领一份阶段奖励。纯函数，改的是存档字典 s。

表 beginner_carnival：_day 阶段、_category 类、_order 类里第几个；_type 1 是任务（条件和奖励在 _achievement 指的成就，_achvType 8），2 是阶段奖励（_reward 礼盒）。
客户端 BeginnerCarnivalUtil：阶段一直全开（GetDayCount 是最大阶段数）；任务完成 = 有这个成就；阶段奖励可领 = 该阶段的任务全完成；全领完后入口消失。
任务的达成走成就那一套（services/achievement_count），所以这里只算 {成就: (当前, 门槛)}。
门槛是成就表的 _checkCount，NEED 里的按说明文本。COUNTS 的来源：
  "cum_…"（achv_cum 的累计计数）、"train"（熟練度訓練次数）、"role_train"（角色训练次数）、"level"（分队等级，门槛在 LEVELS）、"role30"（到 30 级的角色数）、"power"（队伍总战力）、
  "raid" / "raid_damage"（レイドバトル）、整数（任务号，完成了就算）。一类的三个任务来源不一样时写三个。
自定的：「自動探索」原版指副本扫荡，那个功能没有开放，这里算战斗训练的扫荡（自動訓練）次数。

存档键 beginner_carnival：{"start": 第一次打开的时间, "received": {任务 id: 领取时间}}。
"""
from . import achievement as AC
from . import bag as B
from . import currency as CUR
from . import quest as QS
from .mail import bag_fits
from .rewards import Rewards
from .role_data import instances

KEY = "beginner_carnival"
TASK, STAGE = 1, 2
ROLE_LEVEL = 30
LEVELS = (5, 10, 20)
NEED = {202009522: 10}                                              # 「支援でキャラ10人獲得達成」，表里是 15
COUNTS = {
    (1, 1): (160, 103, 152), (1, 2): "train", (1, 3): "cum_gacha_roles", (1, 4): (41004, 41012, 41018),
    (2, 1): "cum_daily_quest", (2, 2): "level", (2, 3): "cum_quartz", (2, 4): "cum_quartz_master",
    (3, 1): "role_train", (3, 2): "cum_mira_spent", (3, 3): "role30", (3, 4): "cum_material_stage",
    (4, 1): "raid", (4, 2): "cum_slot_open", (4, 3): "cum_kill", (4, 4): "cum_enhance",
    (5, 1): "cum_prologue_hard", (5, 2): ("cum_enhance_weapon", "cum_enhance_armor", "cum_enhance_blue"), (5, 3): "cum_expedition", (5, 4): "cum_melee",
    (6, 1): "power", (6, 2): "raid_damage", (6, 3): "cum_rush", (6, 4): "cum_shop_items",
    (7, 1): "cum_guild_exp", (7, 2): "cum_tournament", (7, 3): ("cum_remake", "cum_remake_weapon", "cum_remake"), (7, 4): "cum_ultimate"}
WEAPON, ARMOR, BLUE = 12, 13, 3                                     # item._class、_rarity
MATERIAL_BOOK, MELEE_BOOK, MATERIAL_CHAPTER, HARD = 1, 2, 19300, 1


class Refused(Exception):
    pass


def tasks(design):
    return [r for r in design.table("beginner_carnival").values() if r["_type"] == TASK]


def power_tasks(design):
    """看队伍总战力的成就。"""
    return [r["_achievement"] for r in tasks(design) if COUNTS[r["_day"], r["_category"]] == "power"]


def progress(design, s, power):
    """{成就: (当前, 门槛)}。power 是现在的队伍总战力。"""
    cum, raid, achievements = s.get("achv_cum") or {}, s.get("raid_all") or {}, design.table("achievement")
    levels = s.get("role_lv") or {}
    now = {"train": s.get("train_count"), "role_train": s.get("char_train_count"), "level": s.get("player_lv"), "power": power, "raid": raid.get("battles"), "raid_damage": raid.get("total"),
           "role30": sum(1 for _, uid, _ in instances(s) if int((levels.get(uid) or {}).get("lv") or 1) >= ROLE_LEVEL)}
    out = {}
    for r in tasks(design):
        aid, source = r["_achievement"], COUNTS[r["_day"], r["_category"]]
        if isinstance(source, tuple):
            source = source[r["_order"] - 1]
        need = NEED.get(aid) or achievements[aid]["_checkCount"]
        if isinstance(source, int):
            out[aid] = (int((QS.get(s, source) or {}).get("status") == QS.COMPLETED), 1)
        else:
            out[aid] = (int((now[source] if source in now else cum.get(source)) or 0), LEVELS[r["_order"] - 1] if source == "level" else need)
    return out


def enhanced(item):
    """强化了一件装备算哪些事（rules/achievement_counts.json 的 events）。"""
    return ["enhance"] + [key for key, hit in (("enhance_weapon", item["_class"] == WEAPON), ("enhance_armor", item["_class"] == ARMOR), ("enhance_blue", item["_rarity"] == BLUE)) if hit]


def remade(item):
    return ["remake"] + ["remake_weapon"] * (item["_class"] == WEAPON)


def stage_cleared(row):
    """通关了一个 training_event 关卡算哪些事。"""
    if row["_book"] == MELEE_BOOK:
        return ["melee_stage"]
    if row["_book"] == MATERIAL_BOOK and row["_chapterStr"] == MATERIAL_CHAPTER:
        return ["material_stage"]
    return ["prologue_hard"] if (row["_book"], row["_chapter"], row["_difficulty"]) == (0, 0, HARD) else []


def receive(design, s, rid, ts):
    """领任务或阶段奖励。返回 {"changes", "updates", "achievement": 领的成就或 0}。"""
    row, book = design.row("beginner_carnival", rid), s.setdefault(KEY, {})
    if not row or str(rid) in (book.get("received") or {}):
        raise Refused("没有这一项或者领过了：%s" % rid)
    if row["_type"] == TASK:
        try:
            got = AC.claim(design, s, row["_achievement"])
        except AC.Already:                                          # 在别处领过奖励，这里只补上记录
            got = {"changes": [], "updates": []}
        except AC.Refused as e:
            raise Refused(str(e))
        out = {"changes": got["changes"], "updates": got["updates"], "achievement": row["_achievement"]}
    else:
        done = s.get("achievements") or {}
        if any(str(r["_achievement"]) not in done for r in tasks(design) if r["_day"] == row["_day"]):
            raise Refused("第 %d 阶段还没全部完成" % row["_day"])
        got, equipped = Rewards(design.table("giftbox"), design.table("itemdrop")).resolve(row["_reward"], force=1), B.equipped_slots(s.get("orbments"))
        if not bag_fits(design, s, got["items"], equipped):
            raise Refused("背包放不下")
        out = {"changes": [], "updates": [], "achievement": 0}
        for t, n in sorted(got["currency"].items()):
            out["updates"] += CUR.grant(s, t, n)[1]
        for iid, n in sorted(got["items"].items()):
            out["changes"] += B.grant(s, B.Rules(design), iid, n, False, None, equipped)
    book.setdefault("received", {})[str(rid)] = ts
    return out
