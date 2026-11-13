"""背包（PlayerBackpack）：物品存储、全量同步（81 → 82）、变更推送（145）、发放 / 扣除。

规则按原版（2026-11-04 查证，见本地 docs/mobile/03-开发计划.md 5.2.2）：
  - 叠加上限按 item 表：リュック里 `_backpack_stack`，倉庫里 `_storage_stack`（装备、大师石英、星石都是 1，一件一格）；
  - 探索中获得的进リュック（客户端教学文本 4010），但 item_setting `_backpack_group` 为 0 的不能进リュック，进倉庫；
    任务物品、キューブ、灵魂、星石有自己的包，不进リュック；
    离开探索地**不**自动搬回倉庫（旧实现那样做是原作者加的）；
  - 其他获得进倉庫。倉庫的分类页签由客户端按 item_setting `_storage_group` 自己分，服务器给哪个倉庫页签号都行，
    这里沿用旧实现的 3 普通 / 4 装备 / 5 素材；
  - 新装备不滚随机词条（原作者的自创体系）。
容量（BackpackType 顺序，82 / 145 的 info 串）：リュック 20（每次 +1、最多 20 次，PC wiki）、倉庫 150（每次 +5，手游 wiki）、
  キューブ 10（手游 wiki）；其余几个包没查到，沿用旧实现的 100。倉庫最多扩到 700（手游 wiki，BUY_LIMIT）。
  扩容价格、步长客户端写死（70 BC，リュック +1 / 倉庫 +5）。飞行船的容量加成留了参数（bonus），第 8 组接上。
  满了拿不到（原版文本 2000104）暂不在发放时强制（2026-11-04 用户同意）：旧代码的商店、邮件、奖励都不先查容量，
  现在限制会"扣了钱却拿不到"；那些模块迁过来、每处先查容量后再打开。移动（25）查目标空位，满了就不动。

和旧实现共用存档 `items`（2f 导力器、2e 装备、第 3 组星石还在旧代码里，按这个格式读写，所以格式不变）：
  {键: {"a": 数量, "slot": 背包槽, "bp": 客户端页签, "loc": 石英所在处, "attr": {...}}}，键 = 物品 id，同 id 第二条起 "<id>@<槽>"；
  槽号来自 item_slot_next，单调递增；客户端物品 uid = "item-<槽>"。
  石英暂时照旧实现：bp 恒 8，另按 loc（2 リュック / 3 倉庫）发一份展示镜像，装在导力器上的只发 8。
  原版是没装的石英放倉庫、装上才进石英包（服务端 Quartz=5 → 客户端 8），2f 做导力器时改过来。
下面的函数只操作装着 items / item_slot_next 的字典 s；发生变化的记录作为 (类型列表, 槽, 物品 id, 数量, attr) 返回，
由调用方组 145 推送（change_json）。删除 = 物品 id 0（客户端按 Id==0 移除）。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_BACKPACK, S_BACKPACK
from ..services import currency as CUR
from ..services.equipment import Wear
from ..services.role_data import instances, sync_role_message

SYNC, SYNC_REPLY, CHANGE, EXTENDED = 81, 82, 145, 146
WEAR, WEAR_REPLY = 33, 34
UNKNOWN, UNKNOW_ITEM = 1, 12
SAVE_KEYS = ("equip_times_v1",)
SELL, SELL_REPLY, DROP, DROP_REPLY, EXCHANGE, EXCHANGE_REPLY, BUY_CAPACITY, BUY_CAPACITY_REPLY = 3, 4, 23, 24, 25, 26, 29, 30
# BackpackRpcErrno（手游 dump）；应答 u32 参数 [0, 错误码]（客户端读第二个）
OK, UNKNOW_BP, EMPTY_SLOT, NO_MORE_EXTEND, INVALID_CARRY, NO_ENOUGH_ITEM, ADD_ITEM_FAIL = 0, 10, 13, 19, 21, 23, 34
NO_ENOUGH_CURR = 200
BAG_DUNGEON, BAG_STORAGE, BAG_QUARTZ = 1, 2, 5     # 服务端 BackpackType
BUY_COST = 70                   # BC，每次扩容（客户端 BuyBackpackCapacity / BuyStorageCapacity 写死）
QUEST, DUNGEON, STORAGE, STORAGE_EQ, STORAGE_MAT, REMAINS, QUARTZ, SOUL, STAR = 1, 2, 3, 4, 5, 6, 8, 9, 16
QUARTZ_CLASSES = (6, 7, 15)
MIRA_TYPE, BC_TYPE = CUR.MIRA, CUR.BC
EQUIP_CLASSES = (4, 5, 12, 13, 14)
# 客户端页签 → 服务端 BackpackType（反汇编 PlayerBackpack.ClientBackpackTypeTransferToBackpackType 的跳转表）
SERVER_TYPE = {1: 3, 2: 1, 3: 2, 4: 2, 5: 2, 6: 6, 7: 4, 8: 5, 9: 7, 10: 2, 11: 2, 12: 2, 13: 2, 14: 2, 16: 8}
BASE_CAP = {1: 20, 2: 150, 3: 100, 4: 100, 5: 100, 6: 10, 7: 100, 8: 100}
BUY_STEP = {1: 1, 2: 5}
BUY_LIMIT = {1: 20, 2: 110}     # リュック最多 +20（PC wiki 1400BC）；倉庫最大 700（手游 wiki）= 150 + 110 次 × 5，wiki 写的 9800BC 对不上


class Rules:
    def __init__(self, design):
        self._items, self._settings = design.table("item"), design.table("item_setting")

    def row(self, iid):
        return self._items.get(iid) or {}

    def page(self, iid):
        """获得时进倉庫的哪个页签（客户端 ClientBackpackType）。"""
        cls = self.row(iid).get("_class", 0)
        if cls in QUARTZ_CLASSES:
            return QUARTZ
        return {1: QUEST, 3: STORAGE_MAT, 8: REMAINS, 9: SOUL, 16: STAR}.get(cls, STORAGE_EQ if cls in EQUIP_CLASSES else STORAGE)

    def rucksack_ok(self, iid):
        return bool(self._settings.get(self.row(iid).get("_setting"), {}).get("_backpack_group"))

    def stack(self, iid, in_rucksack):
        r = self.row(iid)
        return max(1, r.get("_backpack_stack" if in_rucksack else "_storage_stack", 1))


def key_iid(key):
    return int(str(key).split("@", 1)[0])


def equipped_slots(orbments):
    """装在导力器上的石英的背包槽（旧导力器账本：master_sid / slots）。2f 迁导力器后换成那边的接口。"""
    out = set()
    for m in (orbments or {}).values():
        if isinstance(m, dict):
            out |= {int(v) for v in [m.get("master_sid"), *(m.get("slots") or {}).values()] if v}
    return out


def push_types(rec, equipped):
    bp = rec.get("bp") or DUNGEON
    if bp != QUARTZ:
        return [bp]
    return [QUARTZ] if rec["slot"] in equipped else [QUARTZ, rec.get("loc") or STORAGE]


def _in_rucksack(rec):
    return (rec.get("loc") if rec.get("bp") == QUARTZ else rec.get("bp")) == DUNGEON


def _recs(s, iid):
    """该物品的全部记录 [(键, 记录)]，按槽排序。"""
    k0 = str(iid)
    items = s.setdefault("items", {})
    return sorted(((k, r) for k, r in items.items() if k == k0 or k.startswith(k0 + "@")), key=lambda kr: kr[1]["slot"])


def _new_rec(s, iid, rec):
    slot = s.get("item_slot_next") or 1
    s["item_slot_next"] = slot + 1
    rec["slot"] = slot
    items = s.setdefault("items", {})
    items[str(iid) if str(iid) not in items else "%d@%d" % (iid, slot)] = rec
    return rec


def change(rec, iid, equipped):
    """一条记录的 145 变化项（别处改了记录的 attr 等也用它推）。"""
    return push_types(rec, equipped), rec["slot"], iid, rec["a"], rec.get("attr") or {}


def count(s, iid, equipped=()):
    """持有数（装在导力器上的石英不算）。"""
    return sum(r["a"] for _, r in _recs(s, iid) if r["slot"] not in equipped)


def grant(s, rules, iid, amount, in_dungeon, attr=None, equipped=()):
    """发放：先补满同页签已有的叠层，再开新格。给了 attr = 按实例发放（脱下归还等），每件一格不合并。
    返回 [变化]。"""
    page = rules.page(iid)
    # 任务物品、キューブ（未鉴定）、灵魂、星石各有自己的包（キューブ初始 10 格，手游 wiki），探索中也不进リュック
    rucksack = in_dungeon and page in (STORAGE, STORAGE_EQ, STORAGE_MAT, QUARTZ) and rules.rucksack_ok(iid)
    if page == QUARTZ:
        fields = {"bp": QUARTZ, "loc": DUNGEON if rucksack else STORAGE}
    else:
        fields = {"bp": DUNGEON if rucksack else page}
    limit = 1 if attr is not None else rules.stack(iid, rucksack)
    changes, left = [], amount
    for _, rec in _recs(s, iid):
        if left <= 0 or attr is not None:
            break
        if all(rec.get(k) == v for k, v in fields.items()) and rec["slot"] not in equipped and rec["a"] < limit:
            add = min(left, limit - rec["a"])
            rec["a"] += add
            left -= add
            changes.append(change(rec, iid, equipped))
    while left > 0:
        add = min(left, limit)
        rec = _new_rec(s, iid, {"a": add, **fields, **({"attr": dict(attr)} if attr else {})})
        left -= add
        changes.append(change(rec, iid, equipped))
    return changes


def _take_from(s, key, rec, n, iid, equipped):
    if rec["a"] > n:
        rec["a"] -= n
        return change(rec, iid, equipped)
    del s["items"][key]
    return push_types(rec, equipped), rec["slot"], 0, 0, {}


def take(s, iid, amount, equipped=()):
    """扣数量（不够就不扣）。先扣リュック外的。返回 (是否扣成, [变化])。"""
    recs = [(k, r) for k, r in _recs(s, iid) if r["slot"] not in equipped]
    if sum(r["a"] for _, r in recs) < amount:
        return False, []
    changes, left = [], amount
    for k, rec in sorted(recs, key=lambda kr: _in_rucksack(kr[1])):
        if left <= 0:
            break
        n = min(left, rec["a"])
        changes.append(_take_from(s, k, rec, n, iid, equipped))
        left -= n
    return True, changes


def take_slot(s, slot, amount, equipped=()):
    """按背包槽扣（同 id 多格时只动这一格；装备强化、錬成的素材按 uid 指定）。"""
    for k, rec in s.setdefault("items", {}).items():
        if rec["slot"] == slot:
            if rec["a"] < amount:
                return False, []
            return True, [_take_from(s, k, rec, amount, key_iid(k), equipped)]
    return False, []


def bag_of(rec, equipped=()):
    """记录占的是哪个服务端包的格子：石英没装着时按所在处（リュック / 倉庫），装着的占石英包。"""
    if rec.get("bp") == QUARTZ:
        return BAG_QUARTZ if rec["slot"] in equipped else SERVER_TYPE[rec.get("loc") or STORAGE]
    return SERVER_TYPE.get(rec.get("bp") or DUNGEON, BAG_DUNGEON)


def used(s, bag, equipped=()):
    return sum(1 for rec in (s.get("items") or {}).values() if bag_of(rec, equipped) == bag)


def capacity(s, bag, bonus=None):
    bought = int((s.get("backpack_buys") or {}).get(str(bag), 0))
    return BASE_CAP[bag] + bought * BUY_STEP.get(bag, 0) + (bonus or {}).get(bag, 0)


def info_json(s, bonus=None, equipped=()):
    """容量信息：BackpackType 1..8 各 [容量, 已用格数, 最多扩几次, 已扩几次]。"""
    buys = s.get("backpack_buys") or {}
    return json.dumps([[capacity(s, t, bonus), used(s, t, equipped), BUY_LIMIT.get(t, 0), int(buys.get(str(t), 0))]
                       for t in BASE_CAP], separators=(",", ":"))


def find(s, slot):
    """按背包槽找记录，返回 (键, 记录)，找不到 (None, None)。"""
    for k, rec in (s.get("items") or {}).items():
        if rec["slot"] == slot:
            return k, rec
    return None, None


def _fits(rec, fields, limit, equipped):
    return all(rec.get(f) == v for f, v in fields.items()) and rec["slot"] not in equipped and rec["a"] < limit


def exchange(s, rules, src, dst, slot, amount, equipped=()):
    """リュック（1）⇄ 倉庫（2）移动：先补目标里同物品的叠层，再开新格；目标格子不够就整个不动。
    返回 (错误码, [变化])。带 attr 的（装备实例等）只能整格移动，记录原样搬过去。"""
    if {src, dst} != {BAG_DUNGEON, BAG_STORAGE}:
        return UNKNOW_BP, []
    key, rec = find(s, slot)
    if rec is None or bag_of(rec, equipped) != src:
        return EMPTY_SLOT, []
    amount = amount or rec["a"]                       # 0 = 整格
    if amount > rec["a"]:
        return NO_ENOUGH_ITEM, []
    iid, to_ruck = key_iid(key), dst == BAG_DUNGEON
    if to_ruck and not rules.rucksack_ok(iid):
        return INVALID_CARRY, []
    if rec.get("bp") == QUARTZ:
        fields = {"bp": QUARTZ, "loc": DUNGEON if to_ruck else STORAGE}
    else:
        fields = {"bp": DUNGEON if to_ruck else rules.page(iid)}
    free = capacity(s, dst) - used(s, dst, equipped)
    if rec.get("attr"):                               # 实例：整格搬
        if amount != rec["a"] or free < 1:
            return ADD_ITEM_FAIL, []
        old = push_types(rec, equipped), rec["slot"], 0, 0, {}
        rec.update(fields)
        return OK, [old, change(rec, iid, equipped)]
    limit = rules.stack(iid, to_ruck)
    room = sum(limit - r["a"] for _, r in _recs(s, iid) if r is not rec and _fits(r, fields, limit, equipped))
    new_slots = -(-max(0, amount - room) // limit)
    if new_slots and new_slots > free:                # 只有要新开格子时才看空位（叠进已有的格子不占新格）
        return ADD_ITEM_FAIL, []
    changes, left = [_take_from(s, key, rec, amount, iid, equipped)], amount
    for _, r in _recs(s, iid):
        if left and _fits(r, fields, limit, equipped):
            add = min(left, limit - r["a"])
            r["a"] += add
            left -= add
            changes.append(change(r, iid, equipped))
    while left:
        add = min(left, limit)
        changes.append(change(_new_rec(s, iid, {"a": add, **fields}), iid, equipped))
        left -= add
    return OK, changes


def sell(s, rules, costs, bag, sell_list, equipped=()):
    """卖却 {背包槽: 数量}：全部校验通过才卖（有一格不对就都不卖）。得到 item 表 `_sell` 米拉 × 数量，
    加 `_sellCost`（cost 行的货币 / 物品）× 数量。返回 (错误码, [背包变化], [(货币, 数)], [(物品, 数)])。"""
    if bag not in (BAG_DUNGEON, BAG_STORAGE):
        return UNKNOW_BP, [], [], []
    picked = []
    for slot, n in sell_list.items():
        key, rec = find(s, slot)
        if rec is None or bag_of(rec, equipped) != bag:
            return EMPTY_SLOT, [], [], []
        if n <= 0 or n > rec["a"]:
            return NO_ENOUGH_ITEM, [], [], []
        picked.append((key, rec, n))
    changes, cur, got = [], {}, {}
    for key, rec, n in picked:
        iid = key_iid(key)
        row = rules.row(iid)
        cost = costs.get(row.get("_sellCost"), {})
        changes.append(_take_from(s, key, rec, n, iid, equipped))
        for t, a in [(MIRA_TYPE, row.get("_sell", 0)), *zip(cost.get("_currType", []), cost.get("_currAmount", []))]:
            if t and a:
                cur[t] = cur.get(t, 0) + a * n
        for i, a in zip(cost.get("_itemId", []), cost.get("_itemAmount", [])):
            if i and a:
                got[i] = got.get(i, 0) + a * n
    return OK, changes, sorted(cur.items()), sorted(got.items())


def drop(s, bag, slots, equipped=()):
    """丢弃（探索中リュック的"廃棄"）：整格扔掉。返回 (错误码, [变化], [(物品, 数)])。"""
    if bag not in (BAG_DUNGEON, BAG_STORAGE):
        return UNKNOW_BP, [], []
    picked = []
    for slot in dict.fromkeys(slots):                 # 同一格写了两次只算一次
        key, rec = find(s, slot)
        if rec is None or bag_of(rec, equipped) != bag:
            return EMPTY_SLOT, [], []
        picked.append((key, rec))
    changes, dropped = [], []
    for key, rec in picked:
        dropped.append((key_iid(key), rec["a"]))
        changes.append(_take_from(s, key, rec, rec["a"], key_iid(key), equipped))
    return OK, changes, dropped


def _item_json(slot, iid, amount, attr):
    return {"sid": slot, "iid": iid, "amount": amount, "uid": "item-%d" % slot, "attr": attr}


def sync_json(s, equipped=()):
    by_type = {}
    for k, rec in (s.get("items") or {}).items():
        for t in push_types(rec, equipped):
            by_type.setdefault(str(t), {"sid": {}})["sid"][str(rec["slot"])] = \
                _item_json(rec["slot"], key_iid(k), rec["a"], rec.get("attr") or {})
    return json.dumps({"backpack_type": by_type}, ensure_ascii=False, separators=(",", ":"))


def change_json(changes):
    by_type = {}
    for types, slot, iid, amount, attr in changes:
        for t in types:
            by_type.setdefault(str(t), {"sid": {}})["sid"][str(slot)] = _item_json(slot, iid, amount, attr)
    return json.dumps({"backpack_type": by_type}, ensure_ascii=False, separators=(",", ":"))


def change_rpcs(s, changes, equipped=()):
    """145 推送的参数（u32, u64, strs）。客户端 82 之前收到的 145 会丢掉，所以登录时以 82 全量为准。"""
    return [[CHANGE], [0, 1]], [[0]], [[change_json(changes), info_json(s, equipped=equipped)]]


def wear(s, worn, currencies, rules, wear_rules, role_group, uid, eq_type, slot, iid, equipped=()):
    """穿 / 脱一件装备（规则见 services/equipment.Wear）。s 是背包，worn 是 equip_items，currencies 是货币，都原地改；
    先全部校验、算好费用，够了才动。返回 (错误码, [背包变化], [货币变化])。
    存法沿用旧实现：穿上的从背包拿掉、记在 equip_items[角色 uid][装备类型] = {iid, slot 原背包槽, attr}；
    脱下（或被换下）的按原 attr 放回倉庫（新的一格）。客户端身上那件的 uid 是 item-<原背包槽>。"""
    if eq_type not in Wear.TYPE_CLASS:
        return UNKNOWN, [], []
    mine = worn.get(uid) or {}
    if not slot and not iid:                                       # 脱下
        old = mine.pop(str(eq_type), None)
        changes = grant(s, rules, old["iid"], 1, False, old.get("attr") or {}, equipped) if old and old.get("iid") else []
        return OK, changes, []
    key, rec = find(s, slot)
    if not rec or slot in equipped:
        return EMPTY_SLOT, [], []
    if key_iid(key) != iid:
        return UNKNOW_ITEM, [], []
    if not wear_rules.fits(iid, eq_type, role_group):
        return UNKNOWN, [], []
    attr = wear_rules.attrs(iid, rec.get("attr"))
    times, updates, changes = Wear.times(attr), [], []
    if times == 0:                                                 # 回数用完：装備使用券 1 张，没有就 50 BC
        if count(s, Wear.TICKET, equipped) >= 1:
            changes += take(s, Wear.TICKET, 1, equipped)[1]
        else:
            paid, updates = CUR.spend(currencies, [(BC_TYPE, Wear.TICKET_BC)])
            if not paid:
                return NO_ENOUGH_CURR, [], []
    attr = wear_rules.attrs(iid, attr, Wear.after_wear(times))
    changes += take_slot(s, slot, 1, equipped)[1]
    old = mine.get(str(eq_type))
    if old and old.get("iid"):                                     # 换下来的回倉庫（脱下不减回数）
        changes += grant(s, rules, old["iid"], 1, False, old.get("attr") or {}, equipped)
    mine[str(eq_type)] = {"iid": iid, "slot": slot, "attr": attr}
    worn[uid] = mine
    return OK, changes, updates


def register(router):
    def rid(rpc):
        return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0

    @router.route(S_BACKPACK, SYNC)
    def sync(ctx, rpc):
        s = {"items": ctx.state("items", {}), "backpack_buys": ctx.state("backpack_buys", {})}
        equipped = equipped_slots(ctx.state("orbments"))
        info = info_json(s, equipped=equipped)
        chunks = utf8_chunks(sync_json(s, equipped))
        for i, c in enumerate(chunks):                 # 客户端按请求 id 拼接，u32 参数 [错误码, 1 = 最后一片]
            ctx.send(C_BACKPACK, u32=[[SYNC_REPLY], [0, int(i == len(chunks) - 1)]], u64=[[rid(rpc)]], strs=[[c, info]])

    def state(ctx):
        return {"items": ctx.state("items", {}), "item_slot_next": ctx.state("item_slot_next", 1),
                "backpack_buys": ctx.state("backpack_buys", {})}

    def commit(ctx, s, changes):
        for k, v in s.items():
            ctx.put(k, v)
        if changes:
            u32, u64, strs = change_rpcs(s, changes, equipped_slots(ctx.state("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)

    def pay_out(ctx, currencies, updates):
        ctx.put("currencies", currencies["currencies"])
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    def reply(ctx, rpc, cmd, err, strs=((),)):
        ctx.send(C_BACKPACK, u32=[[cmd], [0, err]], u64=[[rid(rpc)]], strs=[list(x) for x in strs])

    def args(rpc):
        return list(rpc.u32[1]) if len(rpc.u32) > 1 else []

    @router.route(S_BACKPACK, WEAR)
    def wear_req(ctx, rpc):
        a = args(rpc) + [0, 0, 0, 0]
        uid = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        role = next((r for _, u, r in instances(ctx.session) if u == uid), None) if uid else None
        group = (ctx.design.row("role", role) or {}).get("_roleGroup") if role else None
        s, worn, currencies = state(ctx), ctx.state("equip_items", {}), {"currencies": ctx.state("currencies", {})}
        if group is None:
            err, changes, updates = UNKNOWN, [], []
        else:
            err, changes, updates = wear(s, worn, currencies, Rules(ctx.design), Wear(ctx.design), group, uid, a[0], a[2], a[3],
                                         equipped_slots(ctx.state("orbments")))
        if err == OK:
            commit(ctx, s, changes)
            ctx.put("equip_items", worn)
            pay_out(ctx, currencies, updates)
        ctx.send(C_BACKPACK, u32=[[WEAR_REPLY], [err]], u64=[[rid(rpc)]], strs=[[]])   # 客户端读第一个数当错误码
        if err == OK:                                              # 角色面板「身上那件」靠 561 刷新
            state_after = dict(ctx.session, items=s["items"], equip_items=worn)
            msg = sync_role_message(ctx.design, state_after, [uid], extra=ctx.legacy.get("role_extra"))
            if msg:
                ctx.send(msg[0], u32=msg[1], strs=msg[2])

    @router.route(S_BACKPACK, EXCHANGE)
    def exchange_req(ctx, rpc):
        a = args(rpc) + [0, 0, 0, 0]
        s = state(ctx)
        err, changes = exchange(s, Rules(ctx.design), a[0], a[1], a[2], a[3], equipped_slots(ctx.state("orbments")))
        if err == OK:
            commit(ctx, s, changes)                    # 先推 145 再回 26
        reply(ctx, rpc, EXCHANGE_REPLY, err)

    @router.route(S_BACKPACK, SELL)
    def sell_req(ctx, rpc):
        """手游上行：u32 [背包类型] + strs [JSON {背包槽: 数量}]（UIStorage 可以一次选多格卖；PC 版是一次一格）。"""
        a = args(rpc)
        text = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else "{}"
        s, rules, currencies = state(ctx), Rules(ctx.design), {"currencies": ctx.state("currencies", {})}
        err, changes, cur, got = sell(s, rules, ctx.design.table("cost"), a[0] if a else 0,
                                      {int(k): int(v) for k, v in json.loads(text).items()},
                                      equipped_slots(ctx.state("orbments")))
        if err == OK:
            for iid, n in got:                         # 卖石英得粉末之类：进倉庫
                changes += grant(s, rules, iid, n, False)
            commit(ctx, s, changes)
            updates = []
            for t, n in cur:
                updates += CUR.grant(currencies, t, n)[1]
            pay_out(ctx, currencies, updates)
        reply(ctx, rpc, SELL_REPLY, err)

    @router.route(S_BACKPACK, DROP)
    def drop_req(ctx, rpc):
        a = args(rpc)
        s = state(ctx)
        err, changes, dropped = drop(s, a[0] if a else 0, a[1:], equipped_slots(ctx.state("orbments")))
        if err == OK:
            commit(ctx, s, changes)
        reply(ctx, rpc, DROP_REPLY, err, [[json.dumps([list(d) for d in dropped], separators=(",", ":"))]])

    @router.route(S_BACKPACK, BUY_CAPACITY)
    def buy_capacity(ctx, rpc):
        """扩容：リュック +1 / 倉庫 +5，每次 70 BC（客户端写死的数）；到上限或 BC 不够就不扣、回错误码。"""
        a = args(rpc)
        bag = a[0] if a else 0
        s, currencies = state(ctx), {"currencies": ctx.state("currencies", {})}
        bought = int(s["backpack_buys"].get(str(bag), 0))
        if bag not in BUY_LIMIT or bought >= BUY_LIMIT[bag]:
            return reply(ctx, rpc, BUY_CAPACITY_REPLY, NO_MORE_EXTEND)
        paid, updates = CUR.spend(currencies, [(BC_TYPE, BUY_COST)])
        if not paid:
            return reply(ctx, rpc, BUY_CAPACITY_REPLY, NO_ENOUGH_CURR)
        s["backpack_buys"][str(bag)] = bought + 1
        ctx.put("backpack_buys", s["backpack_buys"])
        pay_out(ctx, currencies, updates)
        reply(ctx, rpc, BUY_CAPACITY_REPLY, OK)
        ctx.send(C_BACKPACK, u32=[[EXTENDED], [0, 1]], u64=[[0]], strs=[[info_json(s, equipped=equipped_slots(ctx.state("orbments")))]])


def subscribe(events):
    events.on("login", reset_equip_times)


def reset_equip_times(ctx):
    """旧实现给所有装备写了 −1（不限回数）。每个存档登录时按表重置一次（Wear.reset）。"""
    if ctx.state("equip_times_v1"):
        return
    items, worn = ctx.state("items", {}), ctx.state("equip_items", {})
    Wear(ctx.design).reset(items, worn)
    ctx.put("items", items)
    ctx.put("equip_items", worn)
    ctx.put("equip_times_v1", 1)
