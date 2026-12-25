"""等级同步 512：客户端按 uid 查 Level 实体（{"id": level 表的行, "type", "uid", "lv", "xp"}），缺了就抛 LevelException，点角色、开训练面板都会中断。
玩家（1）和游击士（16）两条用客户端写死的 uid；每个角色实例一条（32），id 是角色的 _levelGroup，等级和角色同步 513 里的一样。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_ENERGY, C_LEVEL
from ..proto import MODULES
from . import energy as EN
from .role_data import RoleData, instances

SYNC, UPDATE = (MODULES["level"].down[n] for n in ("Sync", "Update"))
PLAYER, BRACER, ROLE = 1, 16, 32                       # LevelType
PLAYER_UID, BRACER_UID = "d1e613d6-ae76-4002-8429-f3c188a936a8", "7a7bad35-be9d-4980-b98b-77779d83cd94"
PLAYER_ROW, BRACER_ROW = 1, 3                          # level 表的行
KEYS = ("player_lv", "player_xp")
HELD = "player_level_push_pending"                     # 只在会话里：等级变了还没告诉客户端


def entry(row, kind, uid, lv, xp):
    return {"id": row, "type": kind, "uid": uid, "lv": lv, "xp": xp}


def player(state):
    return entry(PLAYER_ROW, PLAYER, PLAYER_UID, int(state.get("player_lv") or 1), int(state.get("player_xp") or 0))


def player_update(state):
    """分队等级 / 经验变了：Update 513。手游比 PC 多读 u32[1][0]（角色升了几级，分队用不到，给 0），缺了客户端抛越界、顶栏不刷新。"""
    return C_LEVEL, [[UPDATE], [0]], [[json.dumps(player(state), separators=(",", ":"))]]


def gain(design, s, exp, now):
    """加分队经验（level_ival 是每级要的，升到表里的最高级为止）。升级了 AP 回满，返回 AP 的更新；分队等级自己的更新是 player_update。"""
    row, old, xp = design.row("level", PLAYER_ROW), int(s.get("player_lv") or 1), int(s.get("player_xp") or 0) + exp
    lv = old
    while lv < row["_lvMax"] and xp >= (need := design.row("level_ival", row["_ivalIdStart"] + lv - row["_lvMin"])["_xpCap"]):
        lv, xp = lv + 1, xp - need
    s["player_lv"], s["player_xp"] = lv, xp
    return EN.level_up(s, EN.Rules(design), now)[1] if lv > old else []


def push(ctx, exp, hold=False):
    """在请求 ctx 里加分队经验，消息接在已经排好的后面。hold：等级先不告诉客户端，等 release（战斗里推的话，击杀动画中间会弹升级横幅）。"""
    if exp <= 0:
        return
    work = ctx.work((*KEYS, *EN.KEYS))
    updates = gain(ctx.design, work, exp, ctx.clock.now().timestamp())
    ctx.put_work(work)
    for update in updates:
        ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])
    ctx.put(HELD, True)
    if not hold:
        release(ctx)


def release(ctx):
    if ctx.state(HELD):
        ctx.put(HELD, None)
        index, u32, strs = player_update(ctx.work(KEYS))
        ctx.send(index, u32=u32, strs=strs)


def levels(design, state):
    out = {PLAYER_UID: player(state),
           BRACER_UID: entry(BRACER_ROW, BRACER, BRACER_UID, 1, 0)}
    roles = RoleData(design)
    for _, uid, rid in instances(state):
        row = design.row("role", rid)
        if row:
            lv, xp = roles.level_xp(state, row, rid, uid)
            out[uid] = entry(row["_levelGroup"] or 1, ROLE, uid, lv, xp)
    return out


def messages(design, state):
    """[(模块, u32, strs)]：DataSegment，先片数再各片。"""
    chunks = utf8_chunks(json.dumps({"levels": levels(design, state)}, ensure_ascii=False, separators=(",", ":")))
    return [(C_LEVEL, [[SYNC], []], [[text]]) for text in (str(len(chunks)), *chunks)]
