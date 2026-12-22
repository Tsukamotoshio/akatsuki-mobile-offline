"""レイドバトル（客户端叫 Challenge，面板 panel_challenge）。纯函数，改的是存档字典 s。

规则（wiki「イベント/レイドバトル」；表 challenge_reward；角色表、怪物组）：
  - 每天（业务日，日本时间 06:00 换日）免费打 3 次，之后每次花 BC。手游 wiki 没写单价，用 PC 版 wiki 的 50 → 100 → 200 → 350 → 500（之后一直 500）。
    次数在出击时扣，撤退、战败不退。
  - BOSS 按星期换属性，带三只同属性的スードルード：角色 1000031–1000037（按属性 1–7）、跟班 1000038 起每个属性三只，怪物组 90001–90007。
    BOSS 2200 万 + 跟班 100 万 × 3 = 2500 万，和 wiki「総ダメージを2500万与えると、戦闘が終了する」一致。
    属性：月 地、火 火、水 水、木 風、金 時、土 空、日 幻。战斗场景表里没有写，用 PC 版 wiki 截图的场景（旧实现，按星期 b08–b14）。
  - 倒计时（wiki）：BOSS 自己的 30 回合，时钟图标显示；归零后宣言「最終制御装置解除！」，解除表里一直压着的 STR、ATS -50%，SPD 提高（幅度自定），之后只放大技
    （角色表的第 3 招，打全场，另扣最大 HP 的 30%）。跟班几乎打不动（表里常驻减伤 99%），BOSS 倒下后解除（自定），各有一招支援アーツ（24400–24402），见 services/battle/final、ai。
  - 伤害 = 敌方全体实际掉的血（被回复的不算），分数 = 伤害 / 1000（客户端 GetChallengeTotalDamageText 和 challenge_reward 的门槛都是这个单位）。
  - 参加赏（_rewardType 4）：每打一场给一份。
  - 世界目标（_rewardType 3）/ 公会目标（_rewardType 5）：第二天 06:00 以后点「報酬受取」领，达到的每一档都给（客户端每一档单独标「達成」），直接进仓库，放不下就不领。
    （奖励弹窗的说明按类型是文本 2363「鑑定しなければ…」；一次登录里第一次打开时客户端显示的是预制体默认的 2361「メールボックスに…」，不是真的寄邮件。）
    世界目标原版是全服玩家的合计，离线版按「自己的伤害 × WORLD_PLAYERS」（2026-12-21 用户定）；公会目标只算在公会里打的伤害。
    参加过就有得领：一档都没达到时客户端弹「残念ですが…」。没领之前客户端不让出击。
存档键 challenge：{"day": 业务日, "free": 用掉的免费次数, "paid": 花 BC 打的次数, "best": 当天单场最高伤害, "damage": 当天累计伤害, "guild_damage",
  "pending": [{"damage", "guild_damage"}]（以前各天没领的）}。旧实现同名键的格式不同（没有 damage），整个不要。

客户端（反汇编 PlayerChallenge、PanelChallenge）：
  - 同步 sync 272 → 784：8 个整数 [名次（从 0 起）, 当天最高伤害, 剩余免费次数, 有没有可领的, 世界合计分数, 下一次的 BC 价, 到换日的秒数（负数）, 公会合计分数]
    + [排行榜的键]（变了就清空本地缓存的排行）。
  - 出击 fight 528 [0 免费 / 1 花 BC]：客户端发完就关面板，成功没有应答，直接等战斗开场。
  - 打完 786 [奖励 JSON [{id, count}]]：客户端用它重开面板并弹奖励。
  - 领奖 529 → 785：[昨天的世界合计, 昨天的公会合计] + [世界奖励, 公会奖励]，每个是 [[{id, count}, …] …]。
    客户端每个列表各开一次奖励弹窗，但只看得到一个：几档里是最后一档，世界和公会都有时是世界那份。
    所以各档合成一个列表，世界那份带上公会的。
  - 排行：787 好友 [{"uid","rank","hs"} …]（按好友表找名字）；788 总榜（阵容分段，见 modules/challenge）；789 公会 [名次, 分数, …] + ["公会名@id@0@" …]。
  - 出错 65535 [文本 id]：客户端直接弹这条文本。
"""
import json
from datetime import datetime, time, timedelta

from . import bag as B
from . import currency as CUR
from . import dungeon_battle as DB
from ..core.clock import DAY_START, JST, business_day
from .mail import bag_fits

KEY = "challenge"
FREE_PER_DAY = 3
PAID_COSTS = (50, 100, 200, 350, 500)
WORLD_PLAYERS = 100
SCORE_UNIT = 1000
SHARE, FIGHT, GUILD = 3, 4, 5                       # challenge_reward._rewardType
NO_TRIES, NO_BC, BAG_FULL = 155, 1017, 8514        # 文本 id：本日の挑戦回数が上限に達しました / BCが不足しています / 倉庫がいっぱいです。報酬を受け取ることができません
WEEKDAY_ELEMENT = (1, 3, 2, 4, 5, 6, 7)             # 周一 … 周日
WEEKDAY_SCENE = (18, 20, 19, 21, 22, 23, 24)
BOSS, MINION, GROUP = 1000030, 1000038, 90000
MINIONS = 3
BOSS_UID = "raid-boss"
CRAFT_RATE = 1.0
LIMITER, BIG = 24301, "_skill3"                      # BOSS 的被动：几回合的时钟、压低 STR 和 ATS 的「制御装置」；大技在角色表的哪一列
CLOCK, LIFTED, RELEASE = 5251, (5255, 5256), 24317   # 时钟和压低的两个状态；「最終制御装置解除！」
GUARD = (5323, 5342)                                 # 跟班常驻的减伤（合计 99%），BOSS 倒下就解除（自定：不解除打不满 2500 万）
FASTER = 50                                          # 解除后 SPD 加 50%（自定）
FIGHT_KEYS = (KEY, "currencies")
CLAIM_KEYS = (KEY, "items", "item_slot_next")
CLAIM_READ = ("orbments", "backpack_buys")


class Refused(Exception):
    def __init__(self, text, msg):
        super().__init__(msg)
        self.text = text


def roll(saved, day):
    """今天的状态（新字典）。存的是以前某天的就结算：那天打过的进 pending。"""
    today = day.isoformat()
    st = dict(saved) if saved and "damage" in saved else {}
    if st.get("day") == today:
        return st
    pending = list(st.get("pending") or [])
    if st.get("free") or st.get("paid"):
        pending.append({"damage": st["damage"], "guild_damage": st["guild_damage"]})
    return {"day": today, "free": 0, "paid": 0, "best": 0, "damage": 0, "guild_damage": 0, "pending": pending}


def paid_cost(st):
    return PAID_COSTS[min(st["paid"], len(PAID_COSTS) - 1)]


def world_score(damage):
    return damage * WORLD_PLAYERS // SCORE_UNIT


def guild_score(damage):
    return damage // SCORE_UNIT


def seconds_to_reset(now):
    end = datetime.combine(business_day(now) + timedelta(days=1), time(), JST) + DAY_START
    return int((end - now).total_seconds())


def sync_ints(st, now):
    return [0, st["best"], max(0, FREE_PER_DAY - st["free"]), 1 if st["pending"] else 0, world_score(st["damage"]), paid_cost(st),
            -seconds_to_reset(now), guild_score(st["guild_damage"])]


def fight(s, day, paid):
    """扣一次出击次数，返回货币更新。还有免费次数时不收 BC。不行抛 Refused。"""
    st = s[KEY] = roll(s.get(KEY), day)
    if st["free"] < FREE_PER_DAY:
        st["free"] += 1
        return []
    if not paid:
        raise Refused(NO_TRIES, "免费次数用完")
    ok, updates = CUR.spend(s, [(CUR.BC, paid_cost(st))])
    if not ok:
        raise Refused(NO_BC, "BC 不够 %s" % paid_cost(st))
    st["paid"] += 1
    return updates


def settle(saved, day, damage, in_guild):
    """打完一场记伤害，返回新状态。跨了换日的算新的一天。"""
    st = roll(saved, day)
    st["damage"] += damage
    st["best"] = max(st["best"], damage)
    if in_guild:
        st["guild_damage"] += damage
    return st


def _items(row):
    return [(i, n) for i, n in zip(row["_idList"], row["_countList"]) if i > 0 and n > 0]


def tiers(design, kind, score):
    """达到的每一档的物品：[[(物品, 数量), …], …]。"""
    rows = sorted((r for r in design.table("challenge_reward").values() if r["_rewardType"] == kind), key=lambda r: r["_lower"])
    return [_items(r) for r in rows if score >= r["_lower"]]


def fight_reward(design):
    return [p for t in tiers(design, FIGHT, 1) for p in t]


def items_json(pairs):
    return json.dumps([{"id": i, "count": n} for i, n in pairs], separators=(",", ":"))


def _merged(blocks):
    total = {}
    for iid, n in (p for b in blocks for p in b):
        total[iid] = total.get(iid, 0) + n
    return total


def _report(blocks):
    return "[%s]" % (items_json(_merged(blocks).items()) if blocks else "")


def claim(design, s, day):
    """领以前各天的世界、公会目标奖励。返回 (应答的整数, 应答的文本, 背包变化)；没有可领的给 None；仓库放不下抛 Refused。"""
    st = s[KEY] = roll(s.get(KEY), day)
    if not st["pending"]:
        return None
    share = [t for p in st["pending"] for t in tiers(design, SHARE, world_score(p["damage"]))]
    guild = [t for p in st["pending"] for t in tiers(design, GUILD, guild_score(p["guild_damage"]))]
    items, equipped = _merged(share + guild), B.equipped_slots(s.get("orbments"))
    if not bag_fits(design, s, items, equipped):
        raise Refused(BAG_FULL, "仓库放不下")
    changes, rules = [], B.Rules(design)
    for iid, n in sorted(items.items()):
        changes += B.grant(s, rules, iid, n, False, None, equipped)
    last = st["pending"][-1]
    st["pending"] = []
    return [world_score(last["damage"]), guild_score(last["guild_damage"])], [_report(share + guild if share else []), _report(guild)], changes


def battle_spec(design, day):
    """今天的 BOSS 和跟班（旧战斗 run_auto_battle 要的 spec）；表里没有这些角色返回 None。"""
    element, scene = WEEKDAY_ELEMENT[day.weekday()], WEEKDAY_SCENE[day.weekday()]
    minion = MINION + (element - 1) * MINIONS
    lineup = {"enemies": [[BOSS + element, 1]] + [[minion + i, 1] for i in range(MINIONS)], "lv": 1}
    group = GROUP + element
    spec = DB.spec(design, group, BOSS_UID, {str(group): lineup}, {}, scene)
    if spec:
        spec.update(hp_override=True, enemy_craft_rate=CRAFT_RATE, raid=True, ai_skill=round(CRAFT_RATE * 100), source="raid", type=2,
                    final={"clock": CLOCK, "turns": design.row("skill", LIMITER)["_add1_param"][0], "say": RELEASE, "lift": LIFTED, "speed": FASTER, "guard": GUARD, "skill": design.row("role", BOSS + element)[BIG]})
    return spec


def damage_dealt(full, left):
    """敌方全体实际掉的血。full：开场血量；left：现在的血量（还没建账就是没打）。"""
    left = full if left is None else left
    return int(sum(max(0.0, float(a) - max(0.0, float(b))) for a, b in zip(full, left)))
