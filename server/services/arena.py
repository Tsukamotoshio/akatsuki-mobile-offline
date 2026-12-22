"""武術大会（客户端叫 Arena，面板 panel_colosseum）。纯函数，改的是存档字典 s。

两种赛制（ArenaMode）各记各的：0 SPECIAL BATTLE 无限制，1 EXTRA BATTLE 有スコア特攻角色和禁止出场的角色，每周换。
规则（手游 wiki「イベント/武術大会」、游戏内文本 2541、2646–2654、4112、200006211–200007508；[PC] 是 PC 版 wiki 和评论里玩家实测的）：
  - 专用的 4 人编成，没有替补。打一场回 1 AP，撤退不回 [PC]。土壇場マペット不能用（文本 305484）。
  - 一天免费 5 场，之后花 BC：10 → 20 → 40 → 60… [PC]，就是 progressive_price.MarketRefreshPrice 那一列，10 档；一天最多 15 场，和挑战次数赏最高 105 场（一周 7 天）对得上。
  - 赢 +25 分，对方越强越多，最多 +50 [PC]；输了不加不减。名单上 5 个对手全赢再加 50。同一个对手输 3 次就不能再挑战（客户端判断）。
  - 换一批对手：全赢了免费，否则用更新次数（体力 17，最多 3，一小时回 1），再没有就用「武術大会更新チケット」。
  - 开场双方 CP 相同，30 或 45 [PC]：mob_group 100001 / 100002，EXTRA 是 101001 / 101002。
  - 每周四 06:00 按名次和挑战次数发报酬、清零，要重新点「参戦」。报酬表照手游 wiki。
自定的（没有资料）：
  - 别的参赛者有 PLAYERS 人，第 n 名这一周总共拿 PACE × (1 − ln n ÷ ln PLAYERS) 分，按天匀着涨；自己的名次就是分数比自己高的人数。
  - 对手 5 队，实力是自己最强的 4 人平均的 POWER 倍；平均的战斗评价每强 2% 多 1 分。起始 BASE 分（客户端把 0 分当成没参加）。
  - 排名榜上别的参赛者只有战力，点开才凑出队伍，榜上的头像用角色的最高一阶。
  - スコア特攻：EXTRA 每周 4 个角色，编进队里赢了每人多 5 分；禁止 6 个。
  - 战绩里的「再挑戦」当练习：不算次数、分数和 AP。报酬用邮件发，信箱满了先留着。

存档键 arena：{"modes": {"0": 赛制…}}，赛制 = {"week": 这周四, "day": 今天, "used": 今天打了几场, "joined", "score", "won", "lost", "last": [上周名次, 分数], "team": [uid…], "serial": 对手和对战的编号,
  "foes": [{"uid", "index", "name", "alv", "tbp", "average", "win", "kits"}], "records": [最近的在前], "pending": 点了挑战还没开打的 {"foe", "practice", "week"} 或 null, "fight": 正在打的、还没记分的那一场的编号, "owed": [还没寄出的报酬邮件]}。旧实现同名键的格式不同，整个不要。
win：赢了 1，输了每次 −1。
"""
import json
import math
import random
from datetime import date, timedelta

from . import currency as CUR
from . import rival
from .battle import start as BS
from .battle import state as S
from .mail import full
from .role_data import instances

KEY = "arena"
NORMAL, BAN = 0, 1
TEAM_SIZE, FREE, WIN, EXTRA, SWEEP, BASE = 4, 5, 25, 25, 50, 1000
PLAYERS, PACE = 8000, 4000
POWER = (0.7, 0.85, 1.0, 1.1, 1.25)
PLUS, PLUS_ROLES, BAN_ROLES = 5, 4, 6
RECORDS = 10
BATTLE_TYPE, SCENE, MOB_GROUPS = 1, 118, {NORMAL: (100001, 100002), BAN: (101001, 101002)}
REFRESH, TICKET = 17, 95                                           # 体力类型、物品
THEME = {NORMAL: 200007918, BAN: 200007919}
FIELD, FIELD_INFO = 3217, 1007389                                  # グランアリーナ
NO_BC, NOT_READY, NO_REFRESH = 2557, 2651, 2654                    # 弹的文本
THURSDAY = 3

BADGE = {NORMAL: (385, 386, 387, 388, 389, 390, 391, 392, 393, 394, 395, 396), BAN: tuple(range(200000603, 200000615))}       # ×3000 … ×100
RAINBOW, GREEN, GREN = {3: 1121, 4: 1122, 5: 1123}, {3: 1128, 4: 1129, 5: 1130}, 1125
RANKS = ((1, 1, 5, 600, 40), (2, 2, 5, 500, 35), (3, 3, 5, 400, 30), (4, 10, 4, 240, 20), (11, 20, 4, 120, 20), (21, 100, 4, 80, 15), (101, 250, 4, 60, 10), (251, 500, 4, 40, 5),
         (501, 1000, 4, 20, 5), (1001, 2000, 3, 30, 5), (2001, 4000, 3, 20, 3), (4001, 8000, 3, 10, 2))                       # 名次、みっしぃ的星和个数、グレン的个数
COUNTS = ((1, 9, 19995, 3), (10, 25, 19995, 6), (26, 41, 19996, 6), (42, 57, 19996, 9), (58, 73, 19997, 6), (74, 89, 19997, 9), (90, 105, 19998, 6))     # 场数、APチャージ
SENDER, SUBJECT = "運営チーム", "武術大会の報酬"
CONTENT = "武術大会（%s）の報酬をお送りします。\n順位：%d位　スコア：%d　挑戦回数：%d回"
MODE_NAME = {NORMAL: "SPECIAL BATTLE", BAN: "EXTRA BATTLE"}
FIRST = ("蒼い", "紅の", "白銀の", "夜明けの", "静かな", "気ままな", "流浪の", "北風の", "月下の", "黄昏の", "七色の", "はぐれ", "見習い", "無敵の", "眠れる", "真夏の")
LAST = ("遊撃士", "剣士", "魔獣使い", "旅人", "釣り人", "料理長", "導力技師", "シスター", "猟兵", "怪盗", "博士", "ネコ", "みっしぃ", "記者", "船長", "商人")


class Refused(Exception):
    """note：弹给玩家看的文本，没有就只记日志。"""
    def __init__(self, reason, note=0):
        super().__init__(reason)
        self.note = note


# ---- 每周、每天 ----
def week_of(day):
    return day - timedelta((day.weekday() - THURSDAY) % 7)


def _fresh():
    return {"used": 0, "joined": False, "score": 0, "won": 0, "lost": 0, "foes": [], "records": [], "fight": 0}


def roll(s, mode, now):
    """这个赛制今天的状态（在 s 里）。跨周先结算、记下欠的报酬；now：业务日。"""
    if "modes" not in (s.get(KEY) or {}):
        s[KEY] = {"modes": {}}
    week, st = week_of(now).isoformat(), s[KEY]["modes"].setdefault(str(mode), {"week": "", "day": "", "team": [], "last": [0, 0], "serial": 0, "owed": [], "pending": None, **_fresh()})
    if st["week"] != week:
        if st["joined"]:
            place, fights = rank(st["score"], 1), st["won"] + st["lost"]
            st["last"] = [place, st["score"]]
            st["owed"].append({"uid": "arena-%d-%s" % (mode, st["week"]), "format": 1, "read": False, "subject": SUBJECT, "sender": SENDER, "giftbox": 0,
                               "content": CONTENT % (MODE_NAME[mode], place + 1, st["score"], fights), "items": {str(i): n for i, n in rewards(mode, place + 1, fights).items()}})
        st.update(_fresh(), week=week)
    if st["day"] != now.isoformat():
        st.update(day=now.isoformat(), used=0)
    return st


def post(s, st, ts):
    """把欠的报酬寄出去，信箱满了的留着。返回寄了几封。"""
    sent = 0
    while st["owed"] and not full(s):
        s.setdefault("mails", []).append({**st["owed"].pop(0), "ts": int(ts)})
        sent += 1
    return sent


def rewards(mode, place, fights):
    """{物品: 个数}。place 从 1 数。"""
    out = {}
    for i, (low, high, star, n, gren) in enumerate(RANKS):
        if low <= place <= high:
            out = {BADGE[mode][i]: 1, RAINBOW[star]: n, GREEN[star]: n, GREN: gren}
    for low, high, item, n in COUNTS:
        if low <= fights <= high:
            out[item] = n
    return out


def reward_blocks(mode):
    """四页：名次、名次 %、分数、挑战次数；手游只有第一页和最后一页。"""
    def block(low, high, items):
        return {"lower_limit": low, "upper_limit": high, "rewards": [{"id": i, "count": n} for i, n in items]}
    return [[block(low, high, rewards(mode, low, 0).items()) for low, high, *_ in RANKS], [], [], [block(low, high, [(item, n)]) for low, high, item, n in COUNTS]]


# ---- 名次和别的参赛者 ----
def passed(st, now):
    """这一周过了几成。"""
    return ((now - date.fromisoformat(st["week"])).days + 1) / 7


def rival_score(n, part):
    """第 n 个别的参赛者（从 1 数，分数从高到低）现在的分数。"""
    return BASE + int(PACE * part * (1 - math.log(n) / math.log(PLAYERS)))


def rank(score, part):
    """名次，从 0 数：分数比自己高的人数。"""
    low, high = 0, PLAYERS
    while low < high:
        middle = (low + high) // 2
        low, high = (middle + 1, high) if rival_score(middle + 1, part) > score else (low, middle)
    return low


def special(known, st, mode):
    """这一周的（スコア特攻, 禁止）角色组。"""
    if mode != BAN:
        return [], []
    groups = sorted({group for group, _ in known})
    picked = random.Random("special-" + st["week"]).sample(groups, min(PLUS_ROLES + BAN_ROLES, len(groups)))
    return picked[:PLUS_ROLES], picked[PLUS_ROLES:]


def _allowed(known, st, mode):
    banned = special(known, st, mode)[1]
    return {key: line for key, line in known.items() if key[0] not in banned}


def person(st, mode, n):
    """第 n 个参赛者的名字、等级和后面用的随机数：同一周里总是一样。"""
    rng = random.Random("%s-%d-%d" % (st["week"], mode, n))
    return {"name": rng.choice(FIRST) + rng.choice(LAST), "alv": rng.randint(20, 80)}, rng


def _strength(n, rng):
    """第 n 个参赛者的实力是自己最强 4 人平均的几倍。"""
    return (1.5 - 0.9 * math.log(n) / math.log(PLAYERS)) * rng.uniform(0.85, 1.15)


def board(design, known, st, mode, now, low, high, base, me):
    """排名榜从 0 数的第 low 到 high 名：[(名次, 分数, 选手)]。base：自己队伍平均的战斗评价；me：自己这一条。"""
    part, known, out = passed(st, now), _allowed(known, st, mode), []
    mine, foes = rank(st["score"], part) if st["joined"] else PLAYERS + 1, {foe["index"]: foe for foe in st["foes"]}
    for place in range(max(0, low), min(high, PLAYERS) + 1):
        if place == mine:
            out.append((place, st["score"], me))
        elif (n := place + (place < mine)) and n <= PLAYERS:
            if n in foes:                                           # 正好在对手名单上的，和名单一致
                out.append((place, rival_score(n, part), foe_info(foes[n])))
                continue
            who, rng = person(st, mode, n)
            tbp = rival.team_score([int(base * _strength(n, rng))] * TEAM_SIZE)
            rids = [line[-1] for line in rival.pick(known, rng)]
            out.append((place, rival_score(n, part), info("npc-%d" % n, who, tbp, rids)))
    return out


def lineup(design, sheet, crafts, known, st, mode, uid, own):
    """点开别人的头像：那一队的 kits。"""
    found = next((f["kits"] for f in (*st["foes"], *(r["foe"] for r in st["records"])) if f["uid"] == uid), None)
    if found:
        return found
    if not uid.startswith("npc-") or not uid[4:].isdigit() or not 1 <= int(uid[4:]) <= PLAYERS:
        raise Refused("没有这个对手 %s" % uid)
    n = int(uid[4:])
    known, rng = _allowed(known, st, mode), person(st, mode, n)[1]
    return [kit for _, kit in rival.team(design, sheet, crafts, known, own, _strength(n, rng), 6, uid, rng)]


# ---- 自己的队伍、对手 ----
def members(s, st):
    """[(角色, uid)]，已经不在的去掉。"""
    owned = {uid: rid for _, uid, rid in instances(s)}
    return [(owned[uid], uid) for uid in st["team"] if uid in owned]


def set_team(design, s, st, uids, banned):
    owned = {uid: rid for _, uid, rid in instances(s)}
    rows = [design.row("role", owned.get(uid)) for uid in uids]
    groups = [row and row["_roleGroup"] for row in rows]
    if not uids or len(uids) > TEAM_SIZE or None in rows or len(set(groups)) != len(groups) or any(row["_nonRegular"] for row in rows) or set(groups) & set(banned):
        raise Refused("编成不对 %s" % uids)
    st["team"] = list(uids)


def eligible(design, s, banned):
    """能编进来的 [(角色, uid)]。"""
    rows = design.table("role")
    return [(rid, uid) for _, uid, rid in instances(s) if rid in rows and not rows[rid]["_nonRegular"] and rows[rid]["_roleGroup"] not in banned]


def best(design, scored):
    """自己最强的一队：scored 是 [(战斗评价, RoleData)]，同一个角色组只算一个。"""
    out = {}
    for one in sorted(scored, key=lambda one: -one[0]):
        out.setdefault(design.row("role", one[1]["id"])["_roleGroup"], one)
    return list(out.values())[:TEAM_SIZE] or [(0, {})]


def draw(design, sheet, crafts, known, st, mode, now, own, rng=random):
    """换一批对手。own：best() 的结果。"""
    known, mine = _allowed(known, st, mode), rank(st["score"], passed(st, now)) + 1
    near = [n for n in range(mine - 15, mine + 16) if n != mine]
    near = [n for n in near if 1 <= n <= PLAYERS]
    st["serial"] += 1
    cap = max((design.row("role", data["id"])["_rarity"] for _, data in own if data), default=rival.MIN_RARITY)
    st["foes"] = []
    for i, (n, power) in enumerate(zip(sorted(rng.sample(near, len(POWER))), sorted(POWER, reverse=True))):
        uid = "foe-%d-%d" % (st["serial"], i)
        team = rival.team(design, sheet, crafts, known, own, power, cap, uid, rng)
        st["foes"].append({"uid": uid, "index": n, **person(st, mode, n)[0], "tbp": rival.team_score([score for score, _ in team]), "average": sum(score for score, _ in team) // len(team), "win": 0, "kits": [kit for _, kit in team]})


def join(st):
    if st["joined"]:
        raise Refused("已经参加了")
    st.update(joined=True, score=BASE)


# ---- 挑战 ----
def price(design, st):
    """现在再打一场的 BC，免费的是 0；一天的次数用完是 None。"""
    if st["used"] < FREE:
        return 0
    return (design.row("progressive_price", st["used"] - FREE + 1) or {}).get("MarketRefreshPrice") or None


def limit(design):
    return sum(row["MarketRefreshPrice"] > 0 for row in design.table("progressive_price").values())


def challenge(design, s, st, uid, banned, practice=False):
    """点了「挑戦」：能打就返回对手。"""
    foe = next((f for f in ([r["foe"] for r in st["records"]] if practice else st["foes"]) if f["uid"] == uid), None)
    team = members(s, st)
    if not st["joined"] or not foe or (not practice and (foe["win"] > 0 or foe["win"] < -2)):
        raise Refused("不能挑战 %s" % uid)
    if len(team) != TEAM_SIZE or any(design.row("role", rid)["_roleGroup"] in banned for rid, _ in team):
        raise Refused("编成不满 4 人，或者有禁止的角色", NOT_READY)
    return foe


def begin(st, mode, kits, me, average, plus, rng=random):
    """开打。me：自己这一条选手信息；average：自己这一队平均的战斗评价；plus：スコア特攻的角色组里自己编了几个。返回开战要的 (spec, side)。
    放 VS 动画的时候跨了周，照打，不扣次数也不记分。"""
    if not st["pending"]:
        raise Refused("还没点挑战")
    foe, scored = st["pending"]["foe"], st["pending"]["week"] == st["week"] and not st["pending"]["practice"]
    st["pending"] = None
    st["serial"] += 1
    st["fight"] = st["serial"] if scored else 0
    spec = {"roles": [kit["role"]["id"] for kit in foe["kits"]], "uids": [kit["role"]["uid"] for kit in foe["kits"]], "group": rng.choice(MOB_GROUPS[mode]), "lv": 1, "cls": 0, "scene": SCENE,
            "trigger_id": 0, "source": KEY, "type": BATTLE_TYPE, "continue": False, "kits": foe["kits"], "unarm": True, "mode": mode, "fight": st["fight"],
            "foe": {key: foe[key] for key in ("uid", "name", "alv", "tbp", "average")}, "me": me, "average": average, "plus": plus}
    return spec, {"starters": [(kit["role"]["id"], kit["role"]["uid"]) for kit in kits], "bench": [], "condition": {}, "kits": kits}


def charge(design, s, st, spec):
    """开成了才扣次数或者 BC（点挑战时查过够）。返回货币更新。"""
    if not spec["fight"]:
        return []
    cost = price(design, st)
    st["used"] += 1
    return CUR.spend(s, [(CUR.BC, cost)])[1] if cost else []


def settle(st, spec, won):
    """打完一场。won：state.winner 的结果，None 是撤退。返回 {"add", "before", "sweep", "record"}；练习、跨了周的、没开成的不记分；每场只记一次。"""
    win, foe, before, add, sweep = won == S.PLAYER, spec["foe"], st["score"], 0, 0
    record = {"result": int(win), "me": spec["me"], "foe": {**foe, "kits": spec["kits"]}}
    line = next((f for f in st["foes"] if f["uid"] == foe["uid"]), None)
    if line and spec["fight"] and spec["fight"] == st["fight"]:
        st["fight"] = 0
        if win:
            add = WIN + min(EXTRA, max(0, (foe["average"] - spec["average"]) * 50 // max(1, spec["average"]))) + PLUS * spec["plus"]
            line["win"] = 1
            sweep = SWEEP if all(f["win"] > 0 for f in st["foes"]) else 0
        else:
            line["win"] -= 1
        st["won" if win else "lost"] += 1
        st["score"] += add + sweep
        st["records"] = [record, *(r for r in st["records"] if r["foe"]["uid"] != foe["uid"])][:RECORDS]
    return {"add": add, "before": before, "sweep": sweep, "record": record}


# ---- 发给客户端的 ----
def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def info(uid, who, tbp, rids, teams=None):
    """ArenaPlayerInfo。"""
    out = {"uid": uid, "ptype": 0, "pid": "", "tbp": tbp, "update": 0, "name": who["name"], "alv": who["alv"], "rids": {str(i): rid for i, rid in enumerate(rids, 1)}}
    return {**out, "ateams": teams} if teams is not None else out


def foe_info(foe):
    return info(foe["uid"], foe, foe["tbp"], [kit["role"]["id"] for kit in foe["kits"]])


def record_json(record):
    """FightRecord：s 是自己，t 是对手。"""
    sides = (("s", record["me"]), ("t", foe_info(record["foe"])))
    return dumps({"result": record["result"], **{side + key: who[key] for side, who in sides for key in ("uid", "tbp", "name", "alv", "ptype", "pid", "rids")}})


def teams_json(kits):
    return {str(i): BS.role_data(kit) for i, kit in enumerate(kits, 1)}


def sync_args(st, now, plus, banned):
    """784 的 7 个整数和 7 个字符串。"""
    place = rank(st["score"], passed(st, now)) if st["joined"] else 0
    return ([place, st["score"], PLAYERS + 1, *st["last"]],
            [str(st["won"]), str(st["lost"]), "0", "0", st["week"], ",".join(map(str, plus)), ",".join(map(str, banned))])
