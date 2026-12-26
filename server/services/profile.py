"""自己的玩家资料：给别人看的那一份（客户端 Friend JSON）。离线时能查看的只有自己。"""
from ..core.context import uid_of
from .guild import KEY as GUILD
from .role_data import RoleData, instances


def name(state):
    return state.get("player_name") or "Player"


def leader(design, state):
    """编成里的第一个角色 (角色 id, 等级)；编成是空的就取第一个拥有的，一个都没有是 (0, 1)。"""
    owned = {uid: rid for _, uid, rid in instances(state)}
    uid = next((u for u in (*(state.get("deploy_uids") or ()), *owned) if u in owned), None)
    row = design.row("role", owned[uid]) if uid else None
    return (owned[uid], RoleData(design).level(state, row, owned[uid], uid)) if row else (0, 1)


def friend(design, state, power, now):
    personal, (rid, rlv), lv = state.get("personal") or {}, leader(design, state), int(state.get("player_lv") or 1)
    return {"uid": uid_of(state), "ptype": 0, "pid": "", "playername": name(state), "alv": lv, "blv": 1, "friendnum": 0, "rid": rid, "rlv": rlv, "rbp": int(power),
            "updatetime": int(now.timestamp()), "teamname": personal.get("teamname") or "", "context": state.get("player_context") or "",
            "gname": (state.get(GUILD) or {}).get("name") or "", **{key: int(personal.get(key) or 0) for key in ("age", "sex", "icon", "area")}}
