"""战斗开始前和分出胜负之后的事，每种来源不同的收尾都在这里。规则本身在 modules/battle。

  begin   开战：备好我方名单、站位、接着上一场的血量，交给 modules/battle 开场
  over    分出胜负：发奖励、计数，返回 202 的字符串
  closed  玩家点完结算（107）：推 209 和回到原处之后的消息
  force_quit  強制終了

会话里的键：in_battle 正在打；battle_mobs 这一场的敌人（连续战是几战合起来的），到 107 为止，source 是来源；RESULT 打完了还没点完的结果；
CONDITION 地城里上一场打完时每人的血量、EP、CP。
"""
import copy
import json
import logging
import random
import threading
from collections import Counter

from . import legacy_resume as LR
from .ids import C_BATTLE, C_CHALLENGE, C_DUNGEON, C_EXPLORATION
from .modules import challenge as challenge_module
from .proto import MODULES
from .services import arena as AR
from .services import battle_reward as BR
from .services import challenge as CH
from .services import conquering as CQ
from .services import dungeon as DG
from .services import dungeon_battle as DB
from .services import endless_tower as ET
from .services import guild as G
from .services import resume as RS
from .services.airship_session import battle_bonus
from .services.battle import damage
from .services.battle import start as BS
from .services.battle import state as ST
from .services.rewards import Rewards

log = logging.getLogger(__name__)
RESULT, CONDITION = "battle_result", BS.CONDITION
WON, LOST, FLED = "won", "lost", "fled"
KITS = (CQ.KEY, AR.KEY)                              # 试練の道、武術大会：没有奖励画面
NOTHING = {"items": {}, "sepiths": {}, "exps": {}, "death": 0}
END_REWARD = MODULES["battle"].down["EndReward"]
REMOVE_INTERACT = 514
PROLOGUE, PROLOGUE_BATTLE = "101", 60004             # 序章的任务、打完接着播剧情的那一场
# 秒：客户端收到 209 之后关掉战斗、切回原处要一会儿
BACK, STORY_IN_DUNGEON, STORY_PROLOGUE, HEAL, LEVELS = 1.5, 2.0, 3.5, 2.5, 5.0


def _later(seconds, fn, *args):
    timer = threading.Timer(seconds, fn, args)
    timer.daemon = True
    timer.start()


def _safely(what, fn, *args):
    """结算里的一项。出错只记日志，后面的照做，不然客户端等不到 202 / 209 就卡住了。"""
    try:
        return fn(*args)
    except Exception:
        log.exception("战斗收尾出错：%s", what)


def _rewards(design):
    return Rewards(design.table("giftbox"), design.table("itemdrop"))


# ---- 开战 ----
def begin(conn, spec, side=None):
    """side：来源自己定好的我方 {"starters", "bench": [(角色, uid)], "slots", "kits", "condition"}，不给就是主编成。返回开成没有。"""
    import battlestats
    state = conn.state
    for key in (BS.FIGHT, RESULT):
        state.pop(key, None)
    if not state.get("dungeon_instance"):
        state.pop(CONDITION, None)
    try:
        side = {"condition": LR.condition(conn), **(side or main_side(conn))}
        state.update(in_battle=True, battle_mobs=DB.whole([spec, *spec.get("next", ())]))
        opened = conn.opener(spec, side)
    except Exception:
        log.exception("开战出错")
        opened = False
    if opened:
        _safely("戦闘手帳", battlestats.battle_start, conn)
    else:
        drop(conn)                                   # 别留在「战斗中」，不然以后都开不了战
    return opened


def drop(conn):
    """这一场不打了。"""
    for key in ("in_battle", "battle_mobs", RESULT, BS.FIGHT):
        conn.state.pop(key, None)


def main_side(conn):
    run = conn.state.get(DG.RUN)
    starters, bench = conn.team_members(run if RS.in_dungeon(run) else None)      # 通关了还没离开的不算
    return {"starters": starters, "bench": bench, "slots": conn.state.get("deploy_slots")}


def open_dungeon(conn, uid, spec):
    """地城里碰到敌人。不开、返回 False 的：开场出错；正在打；这只怪这一层已经打死了（客户端抹掉它之前偶尔再发一次交互），补推一次抹掉。"""
    state = conn.state
    if state.get("in_battle"):
        return False
    if str(uid) in (state.get("dungeon_mob_done") or {}).get(state.get("dungeon_floor_name"), ()):
        _remove_mob(conn, uid)
        return False
    return begin(conn, {**spec, "mob": uid})


def open_story(conn, trigger):
    """剧情触发器开的战斗：编成在 rules/story_battles.json。"""
    if conn.state.get("in_battle"):                  # 触发之后隔了 0.2 秒才到这里，可能已经开了
        return
    row = conn.design.row("trigger", trigger) or {}
    spec = DB.story(conn.design, int(trigger), row.get("_aBattleMobGroup"), row.get("_aBattleScene") or DG.BATTLE_SCENE, DB.rules(DB.STORY))
    if spec:
        begin(conn, spec)
    else:
        log.warning("剧情战斗 %s 没有编成，不开", trigger)


# ---- 分出胜负 ----
def over(conn, battle):
    """返回 202 的字符串（要排在这一手的演出后面，由 modules/battle 推），别的消息在这里直接推。双方都还站着是撤退。"""
    import battlestats
    import quests as Q
    state, booked, winner = conn.state, conn.state.get("battle_mobs") or {}, ST.winner(battle)
    how, source = {ST.PLAYER: WON, ST.ENEMY: LOST}.get(winner, FLED), booked.get("source")
    state.pop("in_battle", None)
    state[RESULT] = {"how": how, "damage": ST.score(battle)}
    if state.get("dungeon_instance"):
        if how != LOST:
            state[CONDITION] = BS.condition(battle)
        if battle.get("ko"):
            state["dungeon_ko"] = 1                  # 评价看
    reward = None if source in KITS else NOTHING
    if source in KITS:
        _safely("記账", conn._kit_settle, battle)
    elif how == WON:
        reward = _safely("奖励", battle_reward, conn, battle) or NOTHING
        after = {"dungeon": _dungeon_won, "training": _training_won, "tower": _tower_won}.get(source)
        if after:
            reward = {**reward, "items": dict(reward["items"])}
            _safely("%s 的奖励" % source, after, conn, booked, reward)
    if how == WON:
        _safely("戦闘手帳", battlestats.battle_win, conn)
        _safely("讨伐数", conn.story, "killed", Counter(int(r) for r in booked.get("roles") or ()))
    Q.persist(conn)
    return ["true" if how == WON else "false", json.dumps(reward, separators=(",", ":")), "[]"]


def battle_reward(conn, battle):
    """经验、货币（services/battle_reward），返回 202 的 Reward。"""
    import achv
    import currency
    import handlers as H
    design, state = conn.design, conn.state
    lucky = sum(n for wave in battle["waves"] for _ in wave["roles"] for chance, n in G.sepith(design, state.get(G.KEY)) if random.random() * 100 < chance)      # 公会技术：每个敌人掷一次
    battle["sepith"] = battle.get("sepith", 0) + lucky
    exp, money = BR.earned(design, _rewards(design), battle, damage.load()["gift_chance"], random)
    exp_pct, sepith_pct = battle_bonus(design, state)
    exp = exp * (100 + exp_pct) // 100
    money.update({t: n * (100 + sepith_pct) // 100 for t, n in money.items() if t in BR.SEPITH})
    work = {**state, "role_lv": copy.deepcopy(state.get("role_lv") or {})}
    levels = BR.level_up(design, work, battle, exp)
    out = BR.result_json(exp, money, levels)
    state["role_lv"] = work["role_lv"]
    state[RESULT]["levels"] = sum(new - old for *_, old, new in levels)
    for t, n in money.items():
        currency.grant(conn, t, n)                   # 连同地城「獲得物」和ミラ的成就
    for _, uid, rid, old, new in levels:
        if new > old:
            achv.on_role_levelup(conn, rid, new - old, new)
            H.push_role_update_uid(conn, uid)        # 结算画面的属性增量 = 角色现在的数值 − 开战时的
    log.info("战斗奖励：经验 %d，货币 %s，升级 %s", exp, money, [(rid, old, new) for _, _, rid, old, new in levels if new > old])
    return out


def _dungeon_won(conn, booked, reward):
    """记下打死的怪，按楼层分开：uid 只在一层里不重复。"""
    conn.state.setdefault("dungeon_mob_done", {}).setdefault(conn.state.get("dungeon_floor_name"), []).append(str(booked["mob"]))


def _training_won(conn, booked, reward):
    import training as T
    T.extend_reward_json(conn, reward)
    T.after_battle(conn, booked["trigger_id"])


def _tower_won(conn, booked, reward):
    """每次通关的奖励（掉落并进「獲得物一覧」）、三颗评价星、「無限の塔攻略」成就；第一次打过，这一层的任务完成，发初回奖励。规则见 services/endless_tower。"""
    import achv
    import leveling
    import quests as Q
    import rewards as RW
    design, row = conn.design, ET.by_trigger(conn.design, booked["trigger_id"])
    rewards = _rewards(design)
    got, exp = ET.clear_gift(rewards, row), ET.clear_exp(row)
    _safely("塔的通关奖励", lambda: RW.grant_result(conn, {**got, "roles": {}}, tag="无限之塔第%s层通关" % row["_id"]))
    for iid, n in got["items"].items():
        reward["items"][str(iid)] = reward["items"].get(str(iid), 0) + n
    if exp:
        leveling.add_xp(conn, exp)
        conn.state["player_level_push_pending"] = True                 # 结算时就推的话，击杀动画里会弹升级横幅
    if not Q.done(conn, row["_quest"]):
        Q.start(conn, row["_quest"])
        Q.complete(conn, row["_quest"], run_reward=False)
        if gift := ET.first_clear_gift(design, row):
            _safely("塔的初回奖励", lambda: RW.grant_result(conn, rewards.resolve(gift, force=1), tag="无限之塔第%s层初回" % row["_id"]))
    achv.grant(conn, ET.stars(row) + [a for a in [ET.clear_achievement(design, row)] if a])
    log.info("无限之塔第 %s 层打赢：货币 %s、物品 %s、分队经验 %s", row["_id"], got["currency"], got["items"], exp)


# ---- 点完了结算 ----
def closed(conn):
    """107。输了没续战的也走这里。"""
    state = conn.state
    conn.push(C_BATTLE, uint32=[[END_REWARD], []], sint32=[[]], strings=[[]])
    result = state.pop(RESULT, None)
    if not result:                                   # 重复的
        return
    booked, how = state.pop("battle_mobs", None) or {}, result["how"]
    state.pop(BS.FIGHT, None)                        # 留着等续战的，不要了
    source = booked.get("source")
    if state.pop("player_level_push_pending", False):
        import leveling
        _safely("分隊レベル", leveling.push_update, conn)
    if source == "raid":
        _safely("レイドバトル", _raid_end, conn, result["damage"])
    elif source in KITS:
        _safely("结束消息", conn._kit_end, source)
    elif source == "dungeon" and how == WON:
        _later(BACK, _remove_mob, conn, booked["mob"])
    elif source == "story" and how == WON:
        _story_won(conn, booked["trigger_id"])
    elif source == "story":
        _story_lost(conn)
    if how == LOST:
        state.pop(CONDITION, None)
        _later(HEAL, _push_roles, conn, False)       # 客户端把打完的血量写回了队伍，重推角色就按满血重建
    elif result.get("levels"):
        _later(LEVELS, _push_roles, conn, True)
    conn.story_later()


def _push_roles(conn, levels):
    import handlers as H
    if conn.state.get("in_battle"):                  # 这中间又开了一场
        return
    H.push_role_sync(conn)
    if levels:
        H.push_level_sync(conn)


def _remove_mob(conn, uid):
    """地图上的怪不会自己消失，也不能再打。"""
    conn.push(C_DUNGEON, sint32=[[REMOVE_INTERACT], []], strings=[["[[%s,%d,1,0]]" % (uid, DG.MOB)]])


def _story_won(conn, trigger):
    """打赢了接着往下演。演之前不能再点同一个任务点开战：modules/exploration 看 story_battle_clearing。"""
    state = conn.state
    state["story_battle_clearing"] = trigger

    def go_on(conn):
        try:
            conn.story("won", trigger)
        finally:
            conn.state.pop("story_battle_clearing", None)
    _later(STORY_IN_DUNGEON if state.get("dungeon_instance") else STORY_PROLOGUE if trigger == PROLOGUE_BATTLE else BACK, go_on, conn)


def _story_lost(conn):
    """序章里还没有可以回去的地方，要送回城里；之后客户端自己回得去，再推会把街区加载两遍。"""
    import quests as Q
    if not conn.state.get("dungeon_instance") and not Q.done(conn, PROLOGUE):
        _later(BACK, to_city, conn)


def to_city(conn):
    city = int(conn.state.get("last_city") or 101)
    conn.push(C_EXPLORATION, uint32=[[MODULES["exploration"].down["SwitchCity"]], [city, int(conn.state.get("last_map") or (101 if city == 101 else 100))]], strings=[[]])


def _raid_end(conn, hurt):
    """レイドバトル打完，赢、输、撤退都算：记伤害、发参加赏、推 786（客户端重开面板）、记成就。在公会里打的另给ギルドポイント，重发成员名单。"""
    import achv
    import currency
    import items as IT
    import quests as Q
    from .core.clock import SystemClock, business_day
    now, state = SystemClock().now(), conn.state
    st = state[CH.KEY] = CH.settle(state.get(CH.KEY), business_day(now), hurt, bool(state.get(G.KEY)))
    got = []
    for iid, n in CH.fight_reward(conn.design):
        try:
            IT.grant(conn, iid, n)
            got.append((iid, n))
        except Exception:
            log.exception("レイドバトル的参加赏 %s ×%s 发放失败", iid, n)
    _safely("レイドバトル的成就", _raid_count, conn, hurt)
    if state.get(G.KEY):
        _safely("ギルドポイント", currency.grant, conn, G.POINTS, G.RAID_POINTS)
        for index, u32, strs in G.member_rpcs(state, now, achv._team_power(conn)):
            conn.push(index, uint32=u32, strings=strs)
    Q.persist(conn)
    index, u32, s32, strs = challenge_module.sync_rpc(st, now)
    conn.push(index, uint32=u32, sint32=s32, strings=strs)
    conn.push(C_CHALLENGE, uint32=[[challenge_module.D["battle_end_reply"]]], sint32=[[]], strings=[[CH.items_json(got)]])
    log.info("レイドバトル打完：伤害 %s，今天累计 %s", hurt, st["damage"])


def _raid_count(conn, hurt):
    """日間 / 週間在各自的计数里，永久的在 raid_all（旧成就表的 raid_*_all）。"""
    import achv
    for period, mark in (("day", "d"), ("week", "w")):
        counts = achv._period(conn, period)["counts"]
        counts[mark + "_raid"] = int(counts.get(mark + "_raid") or 0) + 1
        counts[mark + "_raid_damage"] = int(counts.get(mark + "_raid_damage") or 0) + hurt
    total = conn.state.setdefault("raid_all", {})
    total.update(total=int(total.get("total") or 0) + hurt, battles=int(total.get("battles") or 0) + 1, best=max(int(total.get("best") or 0), hurt))
    achv.sync_progress(conn)
    if not hurt:
        achv.bump(conn, "cum_raid_zero")


def force_quit(conn, battle):
    """「緊急脱出」：还在打的算输；已经分出胜负、没等到 107 的只补收尾。什么都不推，客户端马上重启。battle：还在打的，没有是 None。"""
    conn.quitting = True
    if battle:
        over(conn, battle)
        conn.state[RESULT]["how"] = LOST
    closed(conn)
