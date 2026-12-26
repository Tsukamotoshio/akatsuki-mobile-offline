"""公会（PlayerGuild），一个人的公会。纯函数，改的是存档字典；不行就抛 Refused（带客户端的错误码），存档没动。

规则来自攻略 wiki 的「ギルド」和 guild_level 表：
  - 创建：通过第一章的「女王生誕祭の支援（1）」（任务 201）、100 万ミラ、名字 2–10 个字（文本 607）。自己是マスター。退出和解散一样，公会没了。
  - 投资：BC / ミラ / セピス 换成设施的经验，一天 6 次，公会等级和技术合算（wiki）。一次给多少、得多少经验看这一级的 _CountN / _XPN，够 _needXP 升级，表里最后一级是顶。
  - 设施：公会等级（group 1）到了 _lockLV 自动开到 1 级（客户端也这么算）。技术可以同时发动 group 1 这一级的 _param 个。
  - 发动的技术在战斗里的效果：带附加效果的技能照技能表（modules/battle 开战时给）；「敵を倒した時、50%の確率で全セピスを1個獲得」读说明文本。
自定（wiki 只说投资和レイドバトル给ギルドポイント，没写数额）：投资给 经验 ÷ 50 点，在公会里打一场レイドバトル给 20 点。
没有的：装备制作、附魔（日服没开放），别的公会和成员（检索是空的）。

存档键 guild（沿用旧实现）：{"uid", "name", "ad_text", "comment", "editTime", "updatetime", "area", "qq", "labels": [6 个役职名，会长的在前], "contribution": 累计投资的经验, "builds": {设施: {"lv", "xp", "active"}}}；
guild_donate {"day": 业务日, "n": 今天投资了几次}，退会也留着。
"""
import json
import re

from ..core.context import ACCOUNT, uid_of
from ..ids import C_GUILD
from ..proto import MODULES
from . import challenge as CH
from . import currency as CUR

M = MODULES["guild"]
KEY, DONATE = "guild", "guild_donate"
KEYS, READ = (KEY, DONATE, "currencies"), ("player_name", "player_lv", CH.KEY, ACCOUNT)
QUEST, PRICE, NAME = 201, 1000000, (2, 10)
PER_DAY, TEXT_MAX = 6, 200                           # 介绍客户端限 150 字
HALL, MASTER = 1, 6                                  # group 1 是公会等级；役职 6 是会长
POINTS, EXP_PER_POINT, RAID_POINTS = 64, 50, 20
LABELS = range(2001229, 2001235)                     # 役职名从会长往下排：マスター … ブロンズ，和役职编号相反（客户端取第 7 − 役职 个）
EQUIP = {"build_weapon": (101, 102, 103), "build_armor": (201, 202, 203), "build_quartz": (301, 302)}      # 没开放，都是 0 级；客户端按这些键取
SEPITH = re.compile(r"(\d+)%の確率で全セピスを(\d+)個")


class Refused(Exception):
    def __init__(self, errno, why):
        super().__init__(why)
        self.errno = M.errno[errno]


def levels(design):
    """{设施: {等级: 行}}。"""
    out = {}
    for row in design.table("guild_level").values():
        out.setdefault(row["_group"], {})[row["_level"]] = row
    return out


def text(design, i):
    return (design.row("text_jp", i) or {}).get("_text") or ""


def builds(design, g):
    """{设施: {"lv", "xp", "active"}}，表里有的都给，该开的开到 1 级。旧存档的等级超过表的按顶级算，发动得比名额多的只留前几项。"""
    table, saved = levels(design), g.get("builds") or {}
    out = {group: {"lv": 0, "xp": 0, "active": False, **(saved.get(str(group)) or {})} for group in table}
    for group, b in out.items():
        b["lv"] = min(b["lv"], max(table[group]))
    out[HALL]["lv"] = max(1, out[HALL]["lv"])
    for group, b in out.items():
        if b["lv"] < 1 and table[group][1]["_lockLV"] <= out[HALL]["lv"]:
            b["lv"] = 1
    for group in active(out)[slots(table, out):]:
        out[group]["active"] = False
    return out


def slots(table, built):
    """能同时发动几项技术。"""
    return table[HALL][built[HALL]["lv"]]["_param"]


def mine(s):
    g = s.get(KEY)
    if not g:
        raise Refused("guild_nil", "没有公会")
    return g


def donations_left(s, day):
    book = s.get(DONATE) or {}
    return PER_DAY - (book.get("n", 0) if book.get("day") == str(day) else 0)


def create(design, s, now, quest_done, area, name, ad, qq):
    if s.get(KEY):
        raise Refused("other_error", "已经有公会了")
    if not NAME[0] <= len(name) <= NAME[1]:
        raise Refused("name_len", "名字长度不对：%r" % name)
    _check_text(ad, qq)
    if not quest_done or not CUR.can_pay(s, [(CUR.MIRA, PRICE)]):
        raise Refused("cost_fail", "条件不够")
    updates = CUR.spend(s, [(CUR.MIRA, PRICE)])[1]
    stamp = int(now.timestamp())
    s[KEY] = {"uid": "g-local-1", "name": name, "ad_text": ad, "comment": "", "editTime": 0, "updatetime": stamp, "area": area, "qq": qq, "contribution": 0,
              "builds": {str(HALL): {"lv": 1, "xp": 0, "active": False}}}
    return updates


def leave(s):
    mine(s)
    s[KEY] = None


def _check_text(*texts):
    if any(len(t) > TEXT_MAX for t in texts):
        raise Refused("str2long", "文字太长")


def edit(s, **fields):
    g = mine(s)
    _check_text(*(v for v in fields.values() if isinstance(v, str)))
    g.update(fields)


def set_labels(s, labels):
    if len(labels) != MASTER:
        raise Refused("other_error", "役职名的个数不对")
    _check_text(*labels)
    edit(s, labels=list(labels))


def donate(design, s, day, group, gifts):
    """投资。gifts：[(货币, 几次)]，可以同时投几种，次数合起来算。返回 {"lv", "xp", "gained", "points", "updates"}。"""
    g, rows = mine(s), levels(design).get(group) or {}
    gifts, times = [(cur, n) for cur, n in gifts if n], sum(n for _, n in gifts)
    if times < 1 or times > donations_left(s, day):
        raise Refused("donate_fail", "今天只能再投 %d 次" % donations_left(s, day))
    built = builds(design, g)
    b = built.get(group)
    row = rows.get(b["lv"]) if b else None
    if not row or b["lv"] == max(rows):
        raise Refused("donate_fail", "设施 %s 不能投资" % group)
    costs = [(cur, (row.get("_Count%d" % cur) or 0) * n) for cur, n in gifts]
    if not all(price for _, price in costs) or not CUR.can_pay(s, costs):
        raise Refused("donate_fail", "付不起或不收：%s" % costs)
    updates, exp = CUR.spend(s, costs)[1], sum(row["_XP%d" % cur] * n for cur, n in gifts)
    b["xp"] += exp
    while b["lv"] < max(rows) and b["xp"] >= rows[b["lv"]]["_needXP"]:
        b["xp"] -= rows[b["lv"]]["_needXP"]
        b["lv"] += 1
    if b["lv"] == max(rows):
        b["xp"] = 0
    g["builds"] = {str(k): v for k, v in builds(design, {"builds": {str(k): v for k, v in built.items()}}).items()}       # 公会升级了，新开的设施也记上
    g["contribution"] = g.get("contribution", 0) + exp
    s[DONATE] = {"day": str(day), "n": PER_DAY - donations_left(s, day) + times}
    points = exp // EXP_PER_POINT
    return {"lv": b["lv"], "xp": b["xp"], "gained": exp, "points": points, "updates": updates + CUR.grant(s, POINTS, points)[1]}


def set_active(design, s, group, on):
    """发动 / 停止一项技术。"""
    g = mine(s)
    built = builds(design, g)
    b = built.get(group)
    if group == HALL or not b or b["lv"] < 1:
        raise Refused("other_error", "设施 %s 不能发动" % group)
    most = slots(levels(design), built)
    if on and not b["active"] and len(active(built)) >= most:
        raise Refused("other_error", "最多发动 %d 项" % most)
    b["active"] = on
    g["builds"] = {str(k): v for k, v in built.items()}


def active(built):
    return [group for group, b in sorted(built.items()) if group != HALL and b["active"] and b["lv"] >= 1]


def skills(design, g):
    """发动着的技术的技能编号。"""
    if not g:
        return []
    built, table = builds(design, g), levels(design)
    return [table[group][built[group]["lv"]]["_skillID"] for group in active(built)]


def sepith(design, g):
    """[(百分比, 个数)]：每打倒一个敌人掷一次，全セピス各得几个。"""
    notes = (text(design, (design.row("skill", sid) or {}).get("_note1")) for sid in skills(design, g))
    return [(int(m[1]), int(m[2])) for m in map(SEPITH.search, notes) if m]


def standing(design, g):
    """成就要的：(公会等级, [各项技术的等级])。"""
    if not g:
        return 0, []
    built = builds(design, g)
    return built[HALL]["lv"], [b["lv"] for group, b in built.items() if group != HALL]


# ---- 下行 ----
def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def info_json(design, s):
    g = s[KEY]
    labels = g.get("labels") or [text(design, i) for i in LABELS]
    return _dumps({"uid": g["uid"], "name": g["name"], "owner_name": s.get("player_name") or "Player", "owner_uid": uid_of(s), "owner_pid": "", "owner_ptype": 0,
                   "ad_text": g.get("ad_text") or "", "comment": g.get("comment") or "", "editTime": int(g.get("editTime") or 0), "QQ": g.get("qq") or "", "Area": int(g.get("area") or 0),
                   "member_count": 1, "updatetime": int(g.get("updatetime") or 0), "log": {}, "rank_label": {str(i): label for i, label in enumerate(labels, 1)},
                   "build": {str(k): {"lv": b["lv"], "xp": b["xp"]} for k, b in builds(design, g).items()},
                   **{field: {str(k): {"lv": 0, "xp": 0} for k in keys} for field, keys in EQUIP.items()}})


def member_rpcs(s, now, power):
    """成员名单（只有自己）：[(模块, u32, strs)]，先报片数，再是那一片：成员 + 役职和贡献。challenge_point 是今天レイドバトル的公会分数。"""
    g = s[KEY]
    uid = uid_of(s)
    member = {uid: {"uid": uid, "playername": s.get("player_name") or "Player", "pid": "", "ptype": 0, "alv": int(s.get("player_lv") or 1), "rbp": int(power)}}
    score = CH.guild_score(CH.roll(s.get(CH.KEY), CH.business_day(now))["guild_damage"])
    fill = {uid: {"rank": MASTER, "contribution": g.get("contribution", 0), "challenge_point": score, "ol_time": int(now.timestamp())}}
    cmd = M.down["members"]
    return [(C_GUILD, [[cmd], []], [["1"]]), (C_GUILD, [[cmd], [1, 0]], [[_dumps(member), _dumps(fill)]])]
