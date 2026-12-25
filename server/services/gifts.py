"""发奖励：把解析好的奖励（services/rewards 的结果）记到账上，排好要发的消息。装不下的背包也照给，角色栏满了的角色不给、弹提示。"""
from ..ids import C_BACKPACK
from . import bag as B
from . import currency as CUR
from . import role_instances as RI
from .role_sync import push as push_roles


def give(ctx, got, in_dungeon=False):
    """got：{"currency": {种类: 数}, "items": {物品: 数}, "roles": {角色: 数}}，都可以没有。in_dungeon：探索中得到的，进リュック。"""
    work, updates, changes = ctx.work(RI.GRANT_KEYS), [], []
    rules, equipped = B.Rules(ctx.design), B.equipped_slots(work.get("orbments"))
    for kind, n in (got.get("currency") or {}).items():
        updates += CUR.grant(work, kind, n)[1]
    for iid, n in (got.get("items") or {}).items():
        changes += B.grant(work, rules, iid, n, in_dungeon, None, equipped)
    roles = [rid for rid, n in (got.get("roles") or {}).items() for _ in range(n)]
    results = [RI.grant(work, rid) if rid not in (work.get("roles_owned") or ()) else RI.add_dupes(work, rid) or RI.FULL for rid in roles]
    if changes:
        u32, u64, strs = B.change_rpcs(work, changes, equipped)
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
    for update in updates:
        index, u32, s32, strs = CUR.update_rpc(update)
        ctx.send(index, u32=u32, s32=s32, strs=strs)
    ctx.put_work(work)
    if RI.FULL in results:
        index, u32, strs = RI.full_message()
        ctx.send(index, u32=u32, strs=strs)
    if roles:
        push_roles(ctx)


def merged(*parts):
    """几份奖励合成一份。"""
    out = {"currency": {}, "items": {}, "roles": {}}
    for part in parts:
        for kind, mine in out.items():
            for key, n in ((part or {}).get(kind) or {}).items():
                mine[key] = mine.get(key, 0) + n
    return out
