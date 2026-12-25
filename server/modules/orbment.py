"""导力器（PlayerOrbment）：同步、插 / 拔石英、石英升级、开槽、强化槽。规则和存档格式见 services/orbment.py。

上行 PlayerOrbmentServerCmd(uint cmd, List<uint>, List<string> [角色实例 uid])；下行 Invoke(cmd, List<uint>, List<string> [uid])：
  256 同步 → 512（DataSegment）；之后推星盘（メディカルクォーツ没有自己的同步请求，靠这一次）
  272 插 [槽, 背包类型, 背包槽] → 528 [槽, 装上的那一格]   失败 65535 [1]
  273 拔 [槽]                  → 529 [槽]                   失败 65535 [2]
  274 石英升级 [槽, 背包类型, 背包槽] → 531 [槽, 5, 背包槽]   失败 65535 [3]（5 = 服务端 Quartz 包；客户端只有收到石英包
      才把升级后的石英重新塞回导力器，所以固定回 5）
  288 开槽 [槽] → 544 [槽]   失败 65535 [4]；289 强化槽 [槽] → 545 [槽]   失败 65535 [5]
客户端处理 528 / 531 时按背包槽去石英页签找石英，所以 145（背包变化）要先发。插拔、升级（装着的）、开槽之后，应答后面
再发一次整个 512、然后 561（这个角色）：
  - 只回 528 / 529 时，客户端自己的导力器记录改了（ライン数、アーツ会变），但导力器面板的槽位行、能力值预览不刷新，
    要关了面板重开才对（旧实现也一样；2026-11-14 实机）。561 晚 0.5 秒再发也不行，补一次 512 面板立刻正确（实机对照过）；
    副作用：客户端收到 512 后会把核心回路的选择列表弹出来（关掉即可），服务器这边避不开（513 Create 只换数据、面板不听它）；
  - 561：角色的属性、EP 上限只在收到角色数据时重算。
开槽 / 强化槽在手游上没找到入口：按钮在 panel_orbment 里（Button_1Socket / Button_2Socket → OpenSubPanelOrbmentSlots），
角色画面的导力器页、所持物都进不去那个画面。规则照客户端实现，只有单元测试。装核心回路时顺带推 530（它现在的经验，客户端据此判断能不能强化）。
核心回路的经验（战斗得）和 530 的其他推送还在旧实现（战斗收口时迁）。
"""
from ..ids import C_BACKPACK, C_ORBMENT, S_ORBMENT
from ..services import bag as B
from ..services import currency as CUR
from ..services.airship import behaviors
from ..services.orbment import MASTER, Orbments
from ..services.role_data import instances, sync_role_message
from ..services.star_stone import Stones

SYNC, INSERT, REMOVE, UPGRADE, UNLOCK, UPGRADE_SLOT = 256, 272, 273, 274, 288, 289
SYNC_REPLY, INSERT_REPLY, REMOVE_REPLY, MASTER_XP, UPGRADE_REPLY, UNLOCK_REPLY, UPGRADE_SLOT_REPLY, ERROR = (
    512, 528, 529, 530, 531, 544, 545, 65535)
INSERT_ERR, REMOVE_ERR, UPGRADE_ERR, UNLOCK_ERR, UPGRADE_SLOT_ERR = 1, 2, 3, 4, 5
SERVER_QUARTZ_BAG = 5
STAR_KEYS = ("star_plates", "roles_owned", "role_dupes", "role_base_gone", "role_uid_override")
SAVE_KEYS = ()


def _bag(ctx):
    return {"items": ctx.state("items", {}), "item_slot_next": ctx.state("item_slot_next", 1),
            **{key: ctx.session.get(key) for key in ("backpack_buys", "ship_bonus")}}


def _role(ctx, uid):
    return next((rid for _, u, rid in instances(ctx.session) if u == uid), None) if uid else None


def _afford(s, currencies, curr, items, equipped):
    return CUR.can_pay(currencies, curr) and all(B.count(s, i, equipped) >= a for i, a in items)


def _pay(s, currencies, curr, items, equipped):
    """先 _afford 过了才调。返回 (背包变化, 货币更新)。"""
    _, updates = CUR.spend(currencies, curr) if curr else (True, [])
    changes = []
    for i, a in items:
        changes += B.take(s, i, a, equipped)[1]
    return changes, updates


def insert(o, s, books, rid, uid, slot, sid):
    """装石英。返回 (成功, 装上的那一格, 受影响的背包槽)。"""
    orb, (key, rec) = o.of_role(rid), B.find(s, sid)
    if not orb or not rec or rec.get("bp") != B.QUARTZ or sid in B.equipped_slots(books):
        return False, 0, ()
    mine = books.get(uid) or {}
    groups = {int(k): (o.quartz(int(v)) or {}).get("_group") for k, v in (mine.get("iids") or {}).items() if int(v or 0)}
    if not o.can_insert(orb, o.ranks(orb, mine), groups, slot, o.quartz(B.key_iid(key))):
        return False, 0, ()
    iid, new = B.key_iid(key), B.split_one(s, sid)
    if slot == 0:
        old = int(mine.get("master_sid") or 0)
        mine["master_sid"], mine["master_iid"] = new, iid
    else:
        old = int((mine.get("slots") or {}).get(str(slot)) or 0)
        mine.setdefault("slots", {})[str(slot)] = new
        mine.setdefault("iids", {})[str(slot)] = iid
    books[uid] = mine
    return True, new, tuple(x for x in {sid, new, old} if x)


def remove(books, uid, slot):
    """拔石英。拔掉的记 0（盖掉表里的默认石英）。返回拔下来的那一格（没装着给 0）。"""
    mine = books.get(uid) or {}
    if slot == 0:
        old = int(mine.pop("master_sid", 0) or 0)
        mine["master_iid"] = 0
    else:
        old = int((mine.get("slots") or {}).pop(str(slot), 0) or 0)
        (mine.get("iids") or {}).pop(str(slot), None)
        mine.setdefault("iids", {})[str(slot)] = 0
    books[uid] = mine
    return old


def register(router):
    def fail(ctx, uid, code):
        ctx.send(C_ORBMENT, u32=[[ERROR], [code]], strs=[[uid]])

    def args(rpc):
        a = list(rpc.u32[1]) if len(rpc.u32) > 1 else []
        return a + [0, 0, 0]

    def uid_of(rpc):
        return rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""

    def push_bag(ctx, s, changes, equipped):
        if changes:
            ctx.put("items", s["items"])
            ctx.put("item_slot_next", s["item_slot_next"])
            u32, u64, strs = B.change_rpcs(s, changes, equipped)
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)

    def pay_out(ctx, currencies, updates):
        ctx.put("currencies", currencies["currencies"])
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    def push_role(ctx, uid, s, books):
        """整个 512（面板刷新），再 561（这个角色的属性）。"""
        payload, _ = Orbments(ctx.design).payload(dict(ctx.session, items=s["items"], orbments=books))
        ctx.send_segment(C_ORBMENT, SYNC_REPLY, payload)
        msg = sync_role_message(ctx.design, dict(ctx.session, items=s["items"], orbments=books), [uid], behaviors(ctx.session))
        if msg:
            ctx.send(msg[0], u32=msg[1], strs=msg[2])

    @router.route(S_ORBMENT, SYNC)
    def sync(ctx, rpc):
        payload, fixes = Orbments(ctx.design).payload(ctx.session)
        if fixes:                                        # 记录里的背包槽失效了、按物品重新找到的：写回
            books = ctx.state("orbments", {})
            for uid, fix in fixes.items():
                mine = books.setdefault(uid, {})
                mine.update({k: v for k, v in fix.items() if k == "master_sid"})
                mine.setdefault("slots", {}).update(fix.get("slots", {}))
            ctx.put("orbments", books)
        ctx.send_segment(C_ORBMENT, SYNC_REPLY, payload)
        work, stones = ctx.work(STAR_KEYS), Stones(ctx.design)       # 每个角色的星盘：没有的话打开面板客户端会空引用
        for index, u32, strs in stones.messages(work, {"plates": [uid for _, uid, _ in instances(work)]}):
            ctx.send(index, u32=u32, strs=strs)

    @router.route(S_ORBMENT, INSERT)
    def insert_req(ctx, rpc):
        uid, (slot, _, sid) = uid_of(rpc), args(rpc)[:3]
        rid, s, books = _role(ctx, uid), _bag(ctx), ctx.state("orbments", {})
        ok, new, touched = insert(Orbments(ctx.design), s, books, rid, uid, slot, sid) if rid else (False, 0, ())
        if not ok:
            return fail(ctx, uid, INSERT_ERR)
        equipped = B.equipped_slots(books)
        ctx.put("orbments", books)
        # 装上的那一格从倉庫页签删掉；从一叠里拆出来的新格在倉庫从没显示过，不用删（旧实现也这样）
        push_bag(ctx, s, B.slot_changes(s, touched, equipped, hide={new} if new == sid else set()), equipped)
        ctx.send(C_ORBMENT, u32=[[INSERT_REPLY], [slot, new]], strs=[[uid]])
        if slot == 0:
            _, rec = B.find(s, new)
            ctx.send(C_ORBMENT, u32=[[MASTER_XP], [int((rec.get("attr") or {}).get("xp") or 0)]], strs=[[uid]])
        push_role(ctx, uid, s, books)

    @router.route(S_ORBMENT, REMOVE)
    def remove_req(ctx, rpc):
        uid, slot = uid_of(rpc), args(rpc)[0]
        if _role(ctx, uid) is None or not 0 <= slot <= 6:
            return fail(ctx, uid, REMOVE_ERR)
        s, books = _bag(ctx), ctx.state("orbments", {})
        old = remove(books, uid, slot)
        equipped = B.equipped_slots(books)
        ctx.put("orbments", books)
        push_bag(ctx, s, B.slot_changes(s, [old] if old else [], equipped), equipped)
        ctx.send(C_ORBMENT, u32=[[REMOVE_REPLY], [slot]], strs=[[uid]])
        push_role(ctx, uid, s, books)

    @router.route(S_ORBMENT, UPGRADE)
    def upgrade_req(ctx, rpc):
        uid, (slot, _, sid) = uid_of(rpc), args(rpc)[:3]
        o, s, books = Orbments(ctx.design), _bag(ctx), ctx.state("orbments", {})
        currencies, equipped = {"currencies": ctx.state("currencies", {})}, B.equipped_slots(books)
        key, rec = B.find(s, sid)
        ok = rec and rec.get("bp") == B.QUARTZ
        up = o.upgrade(B.key_iid(key), int((rec.get("attr") or {}).get("xp") or 0)) if ok else None
        curr, items = o.cost(up[1]) if up else ([], [])
        if not up or not _afford(s, currencies, curr, items, equipped):
            return fail(ctx, uid, UPGRADE_ERR)
        old_iid, (new_iid, _) = B.key_iid(key), up
        changes, updates = _pay(s, currencies, curr, items, equipped)
        target = B.split_one(s, sid)                     # 一叠里只升一个（装着的本来就是一个）
        B.replace_iid(s, target, new_iid)["attr"] = {}  # 新的一级：经验从 0 起（旧实现也是这样）
        owner = None
        for u, mine in books.items():                    # 装着的话导力器账也换成新的 id
            if int(mine.get("master_sid") or 0) == sid and int(mine.get("master_iid") or 0) == old_iid:
                mine["master_iid"], owner = new_iid, u
            for k, v in (mine.get("slots") or {}).items():
                if int(v or 0) == sid and int((mine.get("iids") or {}).get(k) or 0) == old_iid:
                    mine["iids"][k], owner = new_iid, u
        ctx.put("orbments", books)
        push_bag(ctx, s, changes + B.slot_changes(s, {sid, target}, equipped), equipped)
        pay_out(ctx, currencies, updates)
        ctx.send(C_ORBMENT, u32=[[UPGRADE_REPLY], [slot, SERVER_QUARTZ_BAG, target]], strs=[[uid]])
        if owner:
            push_role(ctx, owner, s, books)
        ctx.emit("count", what={"quartz": 1, "master_quartz": int(o.quartz(new_iid)["_type"] == MASTER)})

    def slot_req(ctx, rpc, unlock):
        uid, slot = uid_of(rpc), args(rpc)[0]
        code = UNLOCK_ERR if unlock else UPGRADE_SLOT_ERR
        rid, o = _role(ctx, uid), Orbments(ctx.design)
        orb = o.of_role(rid) if rid is not None else None
        if not orb:
            return fail(ctx, uid, code)
        books, s = ctx.state("orbments", {}), _bag(ctx)
        currencies, equipped = {"currencies": ctx.state("currencies", {})}, B.equipped_slots(books)
        mine = books.get(uid) or {}
        ranks = o.ranks(orb, mine)
        cost_id = (o.unlock_cost if unlock else o.upgrade_cost)(orb, ranks, slot)
        curr, items = o.cost(cost_id) if cost_id is not None else ([], [])
        if cost_id is None or not _afford(s, currencies, curr, items, equipped):
            return fail(ctx, uid, code)
        changes, updates = _pay(s, currencies, curr, items, equipped)
        mine.setdefault("ranks", {})[str(slot)] = ranks[slot] + 1
        books[uid] = mine
        ctx.put("orbments", books)
        push_bag(ctx, s, changes, equipped)
        pay_out(ctx, currencies, updates)
        ctx.send(C_ORBMENT, u32=[[UNLOCK_REPLY if unlock else UPGRADE_SLOT_REPLY], [slot]], strs=[[uid]])
        push_role(ctx, uid, s, books)                    # EP 上限随槽等级变
        ctx.emit("count", what={"slot": int(unlock)})

    router.route(S_ORBMENT, UNLOCK)(lambda ctx, rpc: slot_req(ctx, rpc, True))
    router.route(S_ORBMENT, UPGRADE_SLOT)(lambda ctx, rpc: slot_req(ctx, rpc, False))
