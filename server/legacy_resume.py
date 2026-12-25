"""断线续玩的存取（规则见 services/resume）：什么时候存、存进会话、拼 214 的单位。"""
import json
import logging

from .ids import C_BATTLE, C_STATUS, S_BATTLE
from .modules.status import SYNC_REPLY
from .services import dungeon as DG
from .services import resume as RS
from .services.battle import modifier as M
from .services.battle import start as BS
from .services.battle import state as ST
from .services.battle import status as STATUS
from .services.strength import SEEN, roles

log = logging.getLogger(__name__)
START_TURN = 109
SHOW_LOADING = 229

def persist(conn, frozen):
    import quests as Q
    if conn.state.get(RS.KEY) != frozen:
        conn.state[RS.KEY] = frozen
        Q.persist(conn)


def before(conn, rpcs):
    """轮到下一手：回合边界，存下这场战斗（处理 109 之前，续战时客户端会重发它）。"""
    if conn.state.get("in_battle") and any(r.index == S_BATTLE and r.u32 and START_TURN in r.u32[0] for r in rpcs):
        conn.resuming = False
        persist(conn, RS.freeze(conn.state, saved_keys()))


def after(conn):
    """请求处理完：不在战斗里（或者刚付钱续战，conn.snapshot）时，地城里存一份，别的地方清掉。登录后还没决定续不续（resuming）时不动。"""
    if conn.resuming or conn.state.get("in_battle") and not conn.snapshot:
        return
    conn.snapshot = False
    run = conn.state.get(DG.RUN)
    persist(conn, RS.freeze(conn.state, saved_keys()) if RS.in_dungeon(run) or conn.state.get("in_battle") else None)


def saved_keys():
    import quests as Q
    return *Q.SAVE_KEYS, SEEN                        # 战力的缓存不用跟着续玩


def load(conn):
    """继续：把存下的状态装回会话（重复的请求不再装）。返回掉线时是不是在战斗里。"""
    frozen = conn.state.get(RS.KEY) if conn.resuming else None
    conn.resuming = False
    if frozen:
        conn.state.update(RS.thaw(frozen))
        booked, fight = conn.state.get("battle_mobs") or {}, conn.state.get(BS.FIGHT) or {}
        if booked.get("source") == "dungeon":                              # 这两样是 W5d 之前存下的没有的
            booked.setdefault("mob", conn.state.get("dungeon_mob_uid"))
        if booked.get("source") == "training":                             # R5b 之前存下的没有
            booked.setdefault("te", (conn.state.get("quickbattle") or {}).get("te"))
        fight.setdefault("slots", None)
    return bool(conn.state.get("in_battle"))


def drop(conn):
    """放弃。"""
    conn.resuming = False
    persist(conn, None)


def condition(conn):
    """地城里我方每人的血量、EP、CP {uid: {属性: 值}}：正在打的，或者上一场打完时的，还没打过是空的。"""
    fight = BS.running(conn.state)
    return BS.condition(fight) if fight else conn.state.get(BS.CONDITION) or {}


def units(conn, fight):
    """全部战斗单位。能力值客户端按表算，这里只给现值和被状态改了的。"""
    given = {**fight.get("roles", {}), **{data["uid"]: data for data in fight["info"]["enemy_roles"] or ()}}
    lost = [(u["role"], u["uid"]) for u in BS.members(fight).values() if u["side"] == ST.PLAYER and not given.get(u["uid"])]
    given.update((data["uid"], data) for data in roles(conn.design, conn.state, lost))
    out, there = [], {u["order"] for u in ST.on_field(fight)}               # 倒下的敌人给了上场就又站在原地
    for order, u in sorted(BS.members(fight).items()):
        ours = u["side"] == ST.PLAYER
        base = given.get(u["uid"]) or {"id": u["role"], "uid": u["uid"], "level": u["lv"]}
        base = base if ours else {**base, "attribute": RS.MOB_DEFAULTS}
        changed = {str(a): v for a, v in u["attrs"].items() if v != u.get("table", u["raw"]).get(a)}
        base = {**base, "attribute": {**(base.get("attribute") or {}), **changed}, "item_range": u["traits"].get(M.ITEM_RANGE, 0), "retreat_rate": M.retreat(u)}
        out.append(RS.unit(order, base, RS.PLAYER if ours else RS.ENEMY, order in there, u["hp"], ep=u["ep"], cp=u["cp"],
                           max_hp=u["attrs"][ST.MAX_HP], max_ep=u["attrs"][ST.MAX_EP], spelling=u["spelling"], flags=STATUS.flags(u),
                           tarry=[(*divmod(key, 100), rate) for key, rate in u["rates"].items()]))
    return out


def battle_messages(conn):
    """把掉线时的那一场推给客户端：状态池、房主标记（和开场一样，见 services/battle/turn.begin）、214。
    返回 [(模块哈希, u32, s32, strs)]。"""
    fight = conn.state[BS.FIGHT]
    statuses = json.dumps(STATUS.pools(fight["units"].values()), separators=(",", ":"))
    strings = RS.resume_strings(units(conn, fight), BS.battle_input(fight), ST.score(fight), fight.get("again", 0), fight["sbreak"] is not None)
    log.info("续战：敌人 %s", [u["role"] for u in fight["units"].values() if u["side"] == ST.ENEMY])
    pool = [(C_STATUS, [[SYNC_REPLY], []], [], [[text]]) for text in ("1", statuses)]
    return [*pool, (C_BATTLE, [[SHOW_LOADING], []], [[1]], [[]]),
            (C_BATTLE, [[RS.RESUME], []], [[]], [RS.PIECES]), (C_BATTLE, [[RS.RESUME], []], [[]], [strings])]
