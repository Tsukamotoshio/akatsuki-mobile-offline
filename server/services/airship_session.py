"""飞行船和遠征两个模块共用的：从会话建 Ship、提交、推送。规则在 services/airship。"""
import json

from ..ids import C_BACKPACK, C_ROLE
from . import airship as AS
from . import bag as B
from . import currency as CUR
from . import kizuna
from .battle.hero import Heroes
from .role_data import RoleData, instances

CHANGE_BEHAVIOR = 564
TEAM = (2, 3)                                                      # RoleBehavior：先发、替补
SCORE = {"hp": 2, "str": 6, "def": 7, "ats": 8, "adf": 9, "spd": 10}


def dumps(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def crew_of(design, session):
    """fn(uid) → 船员加成取的属性。"""
    builder, sheet, by_uid = RoleData(design), Heroes(design), {uid: rid for _, uid, rid in instances(session)}

    def crew(uid):
        row = design.row("role", by_uid.get(uid))
        if not row:
            return {}
        data = {"luck": 0, **builder.build(session, by_uid[uid], uid, by_uid), "rarity": row["_rarity"]}
        attrs = sheet.sheet(data, ((session.get("star_plates") or {}).get(uid) or {}).get("attr_sum_list")).attrs
        return AS.crew_params(data, attrs, kizuna.score({key: int(attrs[a]) for key, a in SCORE.items()}))
    return crew


def ship_of(ctx, s):
    return AS.Ship(ctx.design, s, crew_of(ctx.design, ctx.session), ctx.clock.now().timestamp(), lambda uid, rid: ctx.legacy["behavior"](uid, rid) in TEAM)


def limits(design, session):
    """现在的上限加成（存档键 ship_bonus）；没有飞行船数据是 None。"""
    return AS.Ship(design, session, crew_of(design, session), 0).limits() if session.get(AS.KEY) else None


def battle_bonus(design, session):
    """战斗结算的加成（百分点）：（经验, セピス）。"""
    if not session.get(AS.KEY):
        return 0, 0
    ship = AS.Ship(design, session, crew_of(design, session), 0)
    return ship.total(AS.BATTLE_EXP), ship.total(AS.SEPITH)


def commit(ctx, work, ship):
    """写回会话，推背包、角色栏上限、货币，记成就。"""
    if ship.st == (ctx.session.get(AS.KEY) or AS.new()) and not (ship.changes or ship.updates or ship.counts):     # 同步、询问
        return
    work[AS.KEY] = ship.st
    before = ctx.session.get(AS.BONUS_KEY) or {}
    work[AS.BONUS_KEY] = ship.limits()
    ctx.put_work(work)
    equipped = B.equipped_slots(work.get("orbments"))
    if ship.changes:
        u32, u64, strs = B.change_rpcs(work, ship.changes, equipped)
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
    elif work[AS.BONUS_KEY] != before:
        u32, u64, strs = B.info_rpc(work, equipped)
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
    if work[AS.BONUS_KEY]["crew"] != before.get("crew", 0):    # 抽卡按钮按客户端记的角色栏上限拦，上限只随角色同步下发
        ctx.defer(lambda: ctx.legacy["roles_sync"](None))
    for update in ship.updates:
        index, u32, s32, strs = CUR.update_rpc(update)
        ctx.send(index, u32=u32, s32=s32, strs=strs)
    if ship.counts:
        ctx.defer(lambda: ctx.legacy["airship_counts"](ship.counts) or [])


def push_behavior(ctx, ship, uids):
    """这些角色在船上做什么变了：推 Role 564 [角色同步键] + [BehaviorInfo]。"""
    pids = {uid: pid for pid, uid, _ in instances(ctx.session)}
    for uid in uids:
        if uid in pids:
            doing = AS.work_of(ship.st, uid)
            ctx.send(C_ROLE, u32=[[CHANGE_BEHAVIOR], [pids[uid]]], strs=[[dumps({"id": doing, "is_real": bool(doing)})]])
