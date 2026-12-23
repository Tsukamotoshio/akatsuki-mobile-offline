"""无限之塔（6g-1）：塔组、今天开哪几座、每座塔的编成。纯函数。

塔组（endless_tower._group）：0 主塔（250 层）、1 限时塔「青空と太陽の行進曲」（20 层，2020-05-14 – 06-04）、
2 / 3 / 4 三座属性塔（各 180 层，按星期轮换）。每组的开放行在 cron（action 4）：_intargs = [塔组, 背景, 钥匙的体力类型, …]，
关闭行是 action 5；钥匙体力 4096（主塔，按间隔回复）、5001–5004（每日补满，services/energy）。

客户端（反汇编手游 PlayerEndlessTower、PanelEndlessTowerList）：
  - 同步 Sync 2 → 4098：整数客户端不读（照旧发 [0, 1]）；字符串三个——
    [0] {塔组: [队员 uid…]}（各塔的编成：扁平列表，前 4 个先发、之后替补，GetTeamRolesSeparate）、
    [1] [cron 号…]（RemainCronIDs：限次的开放行 _repeattimes ≥ 1 要在这里才算开）、
    [2] {塔组: [站位…]}（8 个数，和主编成的阵形同一种）。
  - 选塔面板 CheckTowerOpen：编成字典里有这个塔组（IsGroupOpend）就直接算开着；否则客户端自己按 cron 的年月日、星期、时间判断。
    所以编成只给今天开着的塔组（服务器照同一张 cron 判断，schedule.open_towers），关着的不给，免得被强行打开。
  - 编成 EditTeam 4：整数 [塔组, 站位…]、字符串 = 队员 uid 列表 → 4100 [错误码] + 字符串 [队员 JSON 数组, 站位 JSON 数组]
    （EditTeamRply：错误码不为 0 交给 TowerErrorHandler；否则写进当前打开的塔组）。只有 [塔组] 的同一条命令是「刷新体力」
    （SendUpdateEnergyReq，客户端里没有调用者），按编成处理：不带队员就回错误码。
存档键 tower_teams {塔组: {"members": [uid…], "deploy": [8 个数]}}；没存过的塔组用玩家当前那套编成（旧实现开战用的那套）。
存过的队员下发时去掉已经不在的角色（当素材吃掉、解雇），一个都不剩就用当前那套编成。

开战 StartStage 1 [层, 是否自动攻略] → 4097 [错误码, 层, 是否自动攻略] + 字符串（自动攻略时 [奖励 JSON]）：
  - 层号是 endless_tower 的行号。能打：这一层的塔组今天开着、同组上一层的任务已完成（第 1 层不用）；不行回 1（9616）。
  - 钥匙：塔组 cron 行的体力类型（主塔 4096、限定塔 5001、属性塔 5002–5004），扣这一层的 _costKey；不够回 [3, 层]（客户端问要不要买）。
    开战就扣，输了不退（旧实现同样）。
  - 客户端收到成功后关掉塔面板，把这座塔的编成（前 4 人先发，其余替补）设成战斗队伍（反汇编 StageStartReply.HandleReply →
    PlayerBattle.set_TeamRoles(GetTeamRoles)），所以服务器的战斗也用这座塔的编成（party）。
  - 敌人：触发器 _trigger 的 mob_group 在表里只有占位，编成读 rules/tower_battles.json（research/mobile/tower_battles.py 生成，来源写在文件里）；
    战斗场景用触发器的；战技 AI 全开（旧实现用户定的）。
  - 楼层说明里的特殊规则（地の試練：打中时有概率中毒……）在 rules/tower_effects.json。
  - 打赢（battle_won）：这一层的任务（每层一个、一步）完成；第一次完成发任务奖励触发器的礼盒（初回クリア報酬）；三颗评价星都给
    （评价条件 wiki 和客户端都没写，旧实现同样全给）。
  - 正在战斗（in_battle）时再来的开战请求（重发、连点）回 1，不再扣钥匙。
  - 自动攻略（wiki「★3評価を得ると自動攻略を選択できる」）：只看评价星不看这个月打没打过（wiki：每月 1 日进度重置后，★3 的层照样能自动攻略）；
    评价星没拿齐回 15（9618），这一层没有 _wipeOutGift 回 13（9619），
    放不下回 11（9620）；扣钥匙、发 _wipeOutGift（分队之外的每次通关奖励：ミラ + 一件掉落），回 [0, 层, 1] + [奖励 JSON]。
    分队经验不给：应答里没有经验这一项（训练关扫荡的应答有），wiki 也没写。

每次通关奖励（wiki 各层的「分隊 / ミラ / ドロップ」三栏）：分队经验 _rExp（主塔每层 50，其余塔空）+ _wipeOutGift（ミラ = _rAmounts，
  掉落 = 说明文本 _rRewardTextId 写的那件；「【確率でもらえる】」的层礼盒里是抽取池，概率没有资料，每次抽一件，和自动攻略一样）。
  正常打赢由桥在结算时发（legacy_bridge.install_endless_tower），物品进结算画面的「獲得物一覧」。
  itemdrop 里和 _rRewardTextId 同号的行（86101…）内容和说明对不上（装备和别的池），是撞号，不用。

买钥匙 BuyKey 3 [层, 个数, 是否自动攻略] → 4099 [错误码, 层, 是否自动攻略]（反汇编 PanelEndlessTower.HandleKeyNotEnoughAfterUpdate、BuyKeyRply）：
  - 客户端开战回 3 时，先发进度数据 Update [cron 的 _intargs[3]] 拿买过几次，单价 = progressive_data 的第 n 个（services/progressive_data），
    个数 = 这一层的 _costKey − 现有钥匙，弹确认框；单价没有（属性塔 _intargs[3] 是 0）就弹「买不了」，不发请求。
  - 总价 = 个数 × 第 n 次的单价（反汇编 mul），所以一次购买不管几把只算一次，买过的次数 +1。
  - 服务器按同样的规则重算（个数不信客户端）：这一层能打（同开战）；塔组没有价格行、序列用完回 6（ILLEGAL_BUY_PRICE）；
    钥匙已经够了直接回成功；BC 不够回 7（CAN_NOT_WITHDRAW，客户端弹 BC 不足）；扣 BC、发钥匙（可以超过上限）、买过的次数 +1。
  - 成功后客户端：自动攻略的再问一次要不要自动攻略，正常的打开编成再开战。

每月重置（wiki：毎月1日に攻略状況がリセットされ、初回クリア報酬が再度入手可能；戦闘評価は引き継がれる）：业务日（日本时间 06:00 换日）
  跨了月，所有塔层的任务从存档里删掉（客户端收 517 Reset 删掉自己的那份），评价星（成就）不动。任务表里这些任务是 _expirable、
  _dateCycle 43200 分（30 天）、从 2023-06-01 06:00 起算，和 wiki 的「每月 1 日」不完全一致，按 wiki。

日间成就「無限の塔を○回挑戦」（9122 / 9140 / 9158，计数键 d_tower）：只算主塔（wiki：この無限の塔を指す）的「挑戦」开战，自动攻略不算。
永久成就「無限の塔攻略」（4101–4125，第 10、20 … 250 层「攻略完成」）：主塔这些层打赢就给（成就表 _achvParent 471 按号排，第 k 个 = 第 10k 层）。
"""
import functools
import json
import os

from . import bag as B
from . import currency as CUR
from . import dungeon_battle as DB
from . import energy as EN
from . import progressive_data as PD
from . import quest as QS
from . import schedule
from .gacha_catalog import role_name
from .mail import bag_fits

KEY = "tower_teams"
MAX_MEMBERS = 8                                    # 4 先发 + 4 替补
STARTERS = 4
DEPLOY_LEN = 8
INVALID_TOWER_ID, KEY_NOT_ENOUGH, ILLEGAL_BUY_PRICE, CAN_NOT_WITHDRAW = 1, 3, 6, 7                        # EndlessTowerErrorNo
BACKPACK_FULL, CAN_NOT_WIPE_OUT, ACHV_NOT_ENOUGH = 11, 13, 15
MAIN_GROUP = 0
CLEAR_ACHV_PARENT, CLEAR_ACHV_STEP = 471, 10                       # 「無限の塔攻略」：第 k 个成就 = 主塔第 10k 层
DAILY_KEY = "d_tower"                                              # 旧成就计数（achv.on_daily）的键
BUY_KEYS = (*EN.KEYS, "currencies", PD.KEY)
WIPE_KEYS = (*EN.KEYS, "items", "item_slot_next", "currencies")
READ = ("quests", "achievements", "player_lv", "orbments", "backpack_buys", "ship_bonus", "in_battle")      # in_battle：旧实现开战记、结束清
RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules")
LINEUPS_PATH, EFFECTS_PATH = os.path.join(RULES, "tower_battles.json"), os.path.join(RULES, "tower_effects.json")
SKILL_RATE = 100                                     # 敌人能用战技时用的概率（%），自定
_lineups = {}


class Refused(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def lineups(path=None):
    """rules/tower_battles.json 的 floors {层号字符串: {"enemies": [[角色, 只数], …], "lv"}}（读一次缓存）。"""
    path = path or LINEUPS_PATH
    if path not in _lineups:
        with open(path, encoding="utf-8") as f:
            _lineups[path] = json.load(f).get("floors") or {}
    return _lineups[path]


@functools.lru_cache(maxsize=2)
def _effects(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["effects"]


def notes(design, tower, roles, path=None):
    """这一层的特殊规则 [(哪一方带着, 句子, [指挥的敌人是第几个])]，见 rules/tower_effects.json。"""
    out = []
    for rule in _effects(path or EFFECTS_PATH):
        if any(tower == x if isinstance(x, int) else x[0] <= tower <= x[1] for x in rule["floors"]):
            leaders = [i for i, rid in enumerate(roles) if "with" in rule and _is(role_name(design, rid), rule["with"])]
            if leaders or "with" not in rule:
                out += [(rule["side"], text, leaders) for text in rule["notes"]]
    return out


def _is(name, said):
    """说明里常常只写名不写姓。"""
    return ((name or "").replace("‧", "・") + "・").startswith(said + "・")


def groups(design):
    """{塔组: {"cron": 开放行号, "energy": 钥匙的体力类型, "price": 买钥匙的价格行（progressive_data，0 = 不能买）, "repeat": _repeattimes}}
    （cron 的 action 4）。"""
    return {r["_intargs"][0]: {"cron": cid, "energy": r["_intargs"][2], "price": r["_intargs"][3], "repeat": r["_repeattimes"]}
            for cid, r in sorted(design.table("cron").items()) if r["_action"] == schedule.ACT_TOWER_OPEN}


def default_team(team_json, deploy):
    """玩家当前那套编成（[[先发×4], [替补×4]] 的 JSON，空位 null）→ (队员列表, 站位)。
    塔的编成是扁平的：先发不满 4 人时没法把替补放在第 5 位以后，就只带先发。"""
    try:
        rows = json.loads(team_json)
    except (TypeError, ValueError):
        rows = []
    starters = [u for u in (rows[0] if rows else []) if u]
    bench = [u for u in (rows[1] if len(rows) > 1 else []) if u] if len(starters) == 4 else []
    return starters + bench, list(deploy or [])


def team_of(saved, group, default, owned=None):
    """(队员, 站位)。owned 给了就去掉不在里面的队员。"""
    entry = (saved or {}).get(str(group))
    members = list(entry.get("members") or []) if isinstance(entry, dict) else []
    if owned is not None:
        have = set(owned)
        members = [u for u in members if u in have]
    if members:
        return members, list(entry.get("deploy") or default[1])
    return default


def sync_strings(design, day, saved, default, owned):
    """4098 的三个字符串。只给今天开着的塔组。owned：玩家拥有的角色实例 uid。"""
    open_groups = schedule.open_towers(design, day)
    teams = {str(g): team_of(saved, g, default, owned) for g in open_groups}
    remain = [g["cron"] for no, g in groups(design).items() if no in open_groups and g["repeat"] >= 1]
    return [json.dumps({g: t[0] for g, t in teams.items()}, separators=(",", ":")),
            json.dumps(remain, separators=(",", ":")),
            json.dumps({g: t[1] for g, t in teams.items()}, separators=(",", ":"))]


def save_team(saved, design, group, members, deploy, default, owned):
    """存一座塔的编成，返回 (新的 tower_teams, 队员, 站位)。塔组不存在、队员不对（空、超过 8 人、重复、不是自己的角色）
    抛 ValueError（什么都不改）。owned：玩家拥有的角色实例 uid。站位不是 8 个数（刷新体力那种只带塔组的）就沿用存过的。"""
    if group not in groups(design):
        raise ValueError("塔组 %s 不存在" % group)
    if not members or len(members) > MAX_MEMBERS or len(set(members)) != len(members) or not set(members) <= set(owned):
        raise ValueError("队员不对：%s" % members)
    if len(deploy) != DEPLOY_LEN:
        deploy = team_of(saved, group, default)[1]
    out = dict(saved or {})
    out[str(group)] = {"members": list(members), "deploy": [int(v) for v in deploy]}
    return out, list(members), [int(v) for v in deploy]


def _done(s, qid):
    return ((s.get("quests") or {}).get(str(qid)) or {}).get("status") == 4


def _open_floor(design, s, tower, day):
    """能打的层的行；不存在、塔组今天没开、同组上一层还没打过都抛 Refused(1)。"""
    row = design.row("endless_tower", tower)
    if not row:
        raise Refused(INVALID_TOWER_ID, "层 %s 不存在" % tower)
    if row["_group"] not in schedule.open_towers(design, day):
        raise Refused(INVALID_TOWER_ID, "塔组 %s 今天没开" % row["_group"])
    prev = next((r for r in design.table("endless_tower").values() if r["_group"] == row["_group"] and r["_sort"] == row["_sort"] - 1), None)
    if prev and not _done(s, prev["_quest"]):
        raise Refused(INVALID_TOWER_ID, "上一层（%s）还没打过" % prev["_id"])
    return row


def _pay_key(design, s, rules, row, now_ts):
    """扣这一层的钥匙，返回体力更新；不够抛 Refused(3)。"""
    energy, cost = groups(design)[row["_group"]]["energy"], row["_costKey"]
    if EN.get(s, rules, energy, now_ts) < cost:
        raise Refused(KEY_NOT_ENOUGH, "钥匙 %s 不够 %s 把" % (energy, cost))
    return EN.spend(s, rules, energy, cost, now_ts)[1]


def start(design, s, rules, tower, day, now_ts):
    """开战前：核对能打、扣钥匙。返回 (行, 体力更新)；不行抛 Refused（s 可能改了一半，调用方丢掉工作副本）。"""
    if s.get("in_battle"):
        raise Refused(INVALID_TOWER_ID, "正在战斗（请求重发或连点）")
    row = _open_floor(design, s, tower, day)
    return row, _pay_key(design, s, rules, row, now_ts)


def battle_spec(design, row, floors):
    """这一层的战斗 spec；编成文件里没有这一层、角色行不存在返回 None。"""
    entry = floors.get(str(row["_id"]))
    trigger = design.row("trigger", row["_trigger"]) or {}
    group, scene = trigger.get("_aBattleMobGroup") or 0, trigger.get("_aBattleScene") or 0
    spec = DB.spec(design, group, "tower-%d" % row["_id"], {str(group): entry}, {}, scene) if entry else None
    if spec:
        spec.update(trigger_id=row["_trigger"], ai_skill=SKILL_RATE, source="tower",
                    notes=notes(design, row["_id"], spec["roles"]))
    return spec


def party(saved, group, default, owned, rid_of):
    """这座塔的编成换成战斗队伍：{"starters", "bench": [(角色, uid)], "slots": 站位}。rid_of：{uid: 角色}。"""
    members, deploy = team_of(saved, group, default, owned)
    team = [(rid_of[u], u) for u in members if u in rid_of]
    return {"starters": team[:STARTERS], "bench": team[STARTERS:], "slots": list(deploy)}


def by_trigger(design, trigger):
    """打完的战斗触发器 → 塔的那一层（不是塔的战斗返回 None）。"""
    return next((r for r in design.table("endless_tower").values() if r["_trigger"] == trigger), None)


def first_clear_gift(design, row):
    """这一层任务的奖励触发器给的礼盒（初回クリア報酬）；没有返回 0。"""
    quest = design.row("quest", row["_quest"]) or {}
    trigger = design.row("trigger", quest.get("_triggerOnReward") or 0) or {}
    return trigger.get("_aGiftboxId") or 0 if trigger.get("_aGiftboxEnabled") else 0


def stars(row):
    return [a for a in row["_stageAchvs"] if a]


def clear_gift(rewards, row):
    """每次通关的ミラ和掉落（_wipeOutGift 抽一次）：{"currency": {类型: 数}, "items": {物品: 数}}。"""
    got = (rewards.resolve(row["_wipeOutGift"], force=1) if row["_wipeOutGift"] else None) or {}
    return {"currency": dict(got.get("currency") or {}), "items": dict(got.get("items") or {})}


def clear_exp(row):
    """每次通关的分队经验（_rExp 是字符串，主塔 "50"，其余塔空）。"""
    text = str(row.get("_rExp") or "").strip()
    return int(text) if text.isdecimal() else 0


def clear_achievement(design, row):
    """这一层打赢给的「無限の塔攻略」成就；没有返回 0。"""
    if row["_group"] != MAIN_GROUP or row["_sort"] % CLEAR_ACHV_STEP:
        return 0
    ids = sorted(i for i, r in design.table("achievement").items() if r.get("_achvParent") == CLEAR_ACHV_PARENT)
    k = row["_sort"] // CLEAR_ACHV_STEP
    return ids[k - 1] if k <= len(ids) else 0


def counts_daily(row):
    """这一层的「挑戦」开战算不算日间「無限の塔を○回挑戦」（自动攻略不调这里，不算）。"""
    return row["_group"] == MAIN_GROUP


def buy_key(design, s, rules, tower, day, now_ts):
    """买够这一层的钥匙。返回 {"energy_updates", "updates": 货币更新, "keys": 买了几把, "price": 花了多少 BC}；
    钥匙已经够了 keys 为 0、什么都不改。不行抛 Refused（s 可能改了一半，调用方丢掉工作副本）。"""
    row = _open_floor(design, s, tower, day)
    group = groups(design)[row["_group"]]
    energy = group["energy"]
    need = row["_costKey"] - EN.get(s, rules, energy, now_ts)
    if need <= 0:
        return {"energy_updates": [], "updates": [], "keys": 0, "price": 0}
    unit = PD.price(design, group["price"], PD.count(s, group["price"])) if group["price"] else -1
    if unit <= 0:
        raise Refused(ILLEGAL_BUY_PRICE, "塔组 %s 的钥匙买不了" % row["_group"])
    ok, updates = CUR.spend(s, [(CUR.BC, unit * need)])
    if not ok:
        raise Refused(CAN_NOT_WITHDRAW, "BC 不够 %s" % (unit * need))
    energy_updates = EN.grant(s, rules, energy, need, now_ts)[1]
    PD.bump(s, group["price"], now_ts)
    return {"energy_updates": energy_updates, "updates": updates, "keys": need, "price": unit * need}


def month_reset(design, s, day, previous):
    """业务日从 previous 换到 day 跨了月：删掉所有塔层的任务，返回删掉的任务号（客户端要推 517）。第一次登录（previous 为空）不删。"""
    if not previous or previous[:7] == day[:7]:
        return []
    gone = []
    for qid in sorted({r["_quest"] for r in design.table("endless_tower").values() if r["_quest"]}):
        gone += [q for _, q in QS.reset(s, qid)]
    return gone


def wipe_out(design, s, rules, rewards, tower, day, now_ts):
    """自动攻略：不战斗，扣钥匙拿 _wipeOutGift。返回 {"energy_updates", "changes", "updates": 货币更新, "got"}；
    不行抛 Refused（s 可能改了一半，调用方丢掉工作副本）。"""
    row = _open_floor(design, s, tower, day)
    if not row["_wipeOutGift"] or not stars(row):                                  # 没有评价星的层也就没有「★3」可言
        raise Refused(CAN_NOT_WIPE_OUT, "层 %s 不能自动攻略" % tower)
    if not all(str(a) in (s.get("achievements") or {}) for a in stars(row)):
        raise Refused(ACHV_NOT_ENOUGH, "层 %s 评价星没拿齐" % tower)
    energy_updates = _pay_key(design, s, rules, row, now_ts)
    got = clear_gift(rewards, row)
    equipped = B.equipped_slots(s.get("orbments"))
    if not bag_fits(design, s, got["items"], equipped):
        raise Refused(BACKPACK_FULL, "背包放不下")
    updates, changes, bag = [], [], B.Rules(design)
    for t, n in sorted(got["currency"].items()):
        updates += CUR.grant(s, t, n)[1]
    for iid, n in sorted(got["items"].items()):
        changes += B.grant(s, bag, iid, n, False, None, equipped)
    return {"energy_updates": energy_updates, "changes": changes, "updates": updates, "got": got}


def gift_json(got):
    """客户端奖励报告（ReportItems）读 currency / item / role 三个键。"""
    return json.dumps({"currency": {str(k): v for k, v in got["currency"].items() if v},
                       "item": {str(k): v for k, v in got["items"].items() if v}, "role": {}}, separators=(",", ":"))
