"""背包的存储规则（物品怎么放、叠、发、扣，同步和变更推送的 JSON）。纯操作存档字典，不发消息。

规则和存档格式见 modules/backpack.py 开头。原来写在背包模块里；导力器（插拔石英）、穿脱装备等别的模块也要动背包，
模块之间不能互相 import，所以放到服务层。
"""
import json
from functools import cached_property

from . import currency as CUR
from .equipment import Wear

CHANGE, EXTENDED = 145, 146     # 推送的命令号：背包变化、容量变化
# BackpackRpcErrno（手游 dump）；应答 u32 参数 [0, 错误码]（客户端读第二个）
OK, UNKNOW_BP, EMPTY_SLOT, NO_MORE_EXTEND, INVALID_CARRY, NO_ENOUGH_ITEM, ADD_ITEM_FAIL = 0, 10, 13, 19, 21, 23, 34
NO_ENOUGH_CURR = 200
BAG_DUNGEON, BAG_STORAGE, BAG_QUARTZ = 1, 2, 5     # 服务端 BackpackType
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
        self._design = design

    @cached_property
    def wear(self):
        return Wear(self._design)

    @cached_property
    def stones(self):
        from .star_stone import Stones                       # star_stone 也用这个文件
        return Stones(self._design)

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


COUNTED = (8351,)                      # 火のエレメント：活动成就「火のエレメントGET」数累计获得多少个
ACCESSORY_CLASS = 4
GAINED = "gained_items"                # 存档键 {物品: 累计获得数, "accessory": 饰品, "r<角色>": 得到这个角色几次}，成就用。发物品、角色的模块都要声明它
ROLE_PREFIX = "r"
STORE = ("items", "item_slot_next", GAINED)                      # 发物品要声明的存档键


def gained(s, key, n=1):
    book = s.setdefault(GAINED, {})
    book[key] = book.get(key, 0) + n


def grant(s, rules, iid, amount, in_dungeon, attr=None, equipped=(), back=False):
    """发放：先补满同页签已有的叠层，再开新格。给了 attr = 按实例发放，每件一格不合并；装备都是，attr 里装備回数那一块没有的补上。星石补星石数据。
    back：脱下的装备放回来，不算获得。返回 [变化]。"""
    if iid in COUNTED:
        gained(s, str(iid), amount)
    elif not back and rules.row(iid).get("_class") == ACCESSORY_CLASS:
        gained(s, "accessory", amount)
    if rules.row(iid).get("_class") in EQUIP_CLASSES:
        attr = rules.wear.attrs(iid, attr)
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
        if page == STAR:                                     # 没有星石数据的，客户端不认
            rules.stones.data(rec, iid)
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


def capacity(s, bag):
    """上限 = 基础 + 扩容买的 + 飞行船给的（ship_bonus，见 services/airship）。"""
    bought = int((s.get("backpack_buys") or {}).get(str(bag), 0))
    return BASE_CAP[bag] + bought * BUY_STEP.get(bag, 0) + int((s.get("ship_bonus") or {}).get(str(bag), 0))


def info_json(s, equipped=()):
    """容量信息：BackpackType 1..8 各 [容量, 已用格数, 最多扩几次, 已扩几次]。"""
    buys = s.get("backpack_buys") or {}
    return json.dumps([[capacity(s, t), used(s, t, equipped), BUY_LIMIT.get(t, 0), int(buys.get(str(t), 0))]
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


def info_rpc(s, equipped=()):
    """146 只推容量信息的参数（u32, u64, strs）。"""
    return [[EXTENDED], [0, 1]], [[0]], [[info_json(s, equipped=equipped)]]


def change_rpcs(s, changes, equipped=()):
    """145 推送的参数（u32, u64, strs）。客户端 82 之前收到的 145 会丢掉，所以登录时以 82 全量为准。"""
    return [[CHANGE], [0, 1]], [[0]], [[change_json(changes), info_json(s, equipped=equipped)]]


def split_one(s, slot):
    """一叠里拆 1 个出来放进新的一格（导力器一个槽只装一个；整叠当成"装着"的话背包里整叠都不见了）。
    不是叠的（数量 1）原样返回这一格。返回拆出来那一格的槽号；找不到给 None。"""
    key, rec = find(s, slot)
    if not rec:
        return None
    if rec["a"] <= 1:
        return slot
    rec["a"] -= 1
    copy = {k: (dict(v) if isinstance(v, dict) else v) for k, v in rec.items() if k not in ("a", "slot")}
    new = _new_rec(s, key_iid(key), {**copy, "a": 1})          # attr 另拷一份，两格以后各改各的
    return new["slot"]


def replace_iid(s, slot, new_iid):
    """把这一格的物品换成 new_iid（石英升级：同一格变成下一级，槽号不变，客户端按槽号找新石英）。返回记录。"""
    key, rec = find(s, slot)
    items = s["items"]
    del items[key]
    items[str(new_iid) if str(new_iid) not in items else "%d@%d" % (new_iid, slot)] = rec
    return rec


def slot_changes(s, slots, equipped=(), hide=()):
    """这些槽现在的样子（145 的变化项）。hide：刚装上导力器的石英，另外从所在页签删掉（只留石英页签）。"""
    out = []
    for slot in slots:
        key, rec = find(s, slot)
        if rec:
            out.append(change(rec, key_iid(key), equipped))
            if slot in hide and rec.get("bp") == QUARTZ:
                out.append(([rec.get("loc") or STORAGE], slot, 0, 0, {}))
    return out
