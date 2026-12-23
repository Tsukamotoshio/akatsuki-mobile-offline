"""等级同步 512：客户端按 uid 查 Level 实体（{"id": level 表的行, "type", "uid", "lv", "xp"}），缺了就抛 LevelException，点角色、开训练面板都会中断。
玩家（1）和游击士（16）两条用客户端写死的 uid；每个角色实例一条（32），id 是角色的 _levelGroup，等级和角色同步 513 里的一样。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_LEVEL
from ..proto import MODULES
from .role_data import RoleData, instances

SYNC, UPDATE = (MODULES["level"].down[n] for n in ("Sync", "Update"))
PLAYER, BRACER, ROLE = 1, 16, 32                       # LevelType
PLAYER_UID, BRACER_UID = "d1e613d6-ae76-4002-8429-f3c188a936a8", "7a7bad35-be9d-4980-b98b-77779d83cd94"
PLAYER_ROW, BRACER_ROW = 1, 3                          # level 表的行


def entry(row, kind, uid, lv, xp):
    return {"id": row, "type": kind, "uid": uid, "lv": lv, "xp": xp}


def player(state):
    return entry(PLAYER_ROW, PLAYER, PLAYER_UID, int(state.get("player_lv") or 1), int(state.get("player_xp") or 0))


def player_update(state):
    """分队等级 / 经验变了：Update 513。手游比 PC 多读 u32[1][0]（角色升了几级，分队用不到，给 0），缺了客户端抛越界、顶栏不刷新。"""
    return C_LEVEL, [[UPDATE], [0]], [[json.dumps(player(state), separators=(",", ":"))]]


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
